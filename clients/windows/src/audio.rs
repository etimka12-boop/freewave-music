use crate::api::ApiClient;
use crate::eq::{EqShared, EqSource, EqState};
use rand::seq::SliceRandom;
use crate::models::{ConnectStatePayload, Track};
use rodio::{Decoder, OutputStream, OutputStreamBuilder, Sink, Source};
use std::collections::{HashMap, HashSet};
use std::io::Cursor;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};
use std::sync::{mpsc, Arc, Mutex, RwLock, RwLockReadGuard, RwLockWriteGuard};
use std::time::{Duration, Instant};

struct SharedBytes(Arc<Vec<u8>>);

impl AsRef<[u8]> for SharedBytes {
    fn as_ref(&self) -> &[u8] {
        self.0.as_slice()
    }
}

fn panic_payload_to_string(payload: Box<dyn std::any::Any + Send>) -> String {
    if let Some(s) = payload.downcast_ref::<&str>() {
        (*s).to_string()
    } else if let Some(s) = payload.downcast_ref::<String>() {
        s.clone()
    } else {
        "unknown panic payload".to_string()
    }
}

fn sniff_format_hint(bytes: &[u8]) -> Option<&'static str> {
    if bytes.len() >= 12 && &bytes[4..8] == b"ftyp" {
        return Some("m4a");
    }
    if bytes.len() >= 4 {
        if &bytes[..3] == b"ID3" || (bytes[0] == 0xFF && (bytes[1] & 0xE0) == 0xE0) {
            return Some("mp3");
        }
        if &bytes[..4] == b"OggS" {
            return Some("ogg");
        }
        if &bytes[..4] == b"fLaC" {
            return Some("flac");
        }
        if &bytes[..4] == b"RIFF" && bytes.len() >= 12 && &bytes[8..12] == b"WAVE" {
            return Some("wav");
        }
    }
    None
}

fn decode_audio_bytes(bytes: Arc<Vec<u8>>) -> Result<Decoder<Cursor<SharedBytes>>, String> {
    let byte_len = bytes.len() as u64;
    if byte_len < 64 {
        return Err("Пустой аудиофайл".into());
    }
    let hint = sniff_format_hint(&bytes);

    let attempt = |use_hint: Option<&'static str>| -> Result<Decoder<Cursor<SharedBytes>>, String> {
        let b = bytes.clone();
        let res = catch_unwind(AssertUnwindSafe(move || {
            let mut builder = Decoder::builder()
                .with_data(Cursor::new(SharedBytes(b)))
                .with_byte_len(byte_len)
                .with_seekable(true)
                .with_gapless(true);
            if let Some(h) = use_hint {
                builder = builder.with_hint(h);
            }
            builder.build()
        }));
        match res {
            Ok(Ok(dec)) => Ok(dec),
            Ok(Err(e)) => Err(format!("Не удалось декодировать аудио ({e})")),
            Err(payload) => {
                let msg = panic_payload_to_string(payload);
                crate::storage::append_diag_log(&format!(
                    "decoder panic (hint={use_hint:?}, len={byte_len}): {msg}"
                ));
                Err("Ошибка декодера аудио".into())
            }
        }
    };

    match attempt(hint) {
        Ok(dec) => Ok(dec),
        Err(first_err) => {
            if hint.is_some() {
                attempt(None).map_err(|_| first_err)
            } else {
                Err(first_err)
            }
        }
    }
}

fn current_default_output_name() -> Option<String> {
    use rodio::cpal::traits::{DeviceTrait, HostTrait};
    catch_unwind(AssertUnwindSafe(|| {
        rodio::cpal::default_host()
            .default_output_device()
            .and_then(|d| d.name().ok())
    }))
    .ok()
    .flatten()
}

fn should_rebind_output_device(current: &Option<String>, latest: &Option<String>, has_stream: bool) -> bool {
    if !has_stream {
        return latest.is_some();
    }
    current != latest
}

fn open_output_stream() -> Option<OutputStream> {
    match catch_unwind(AssertUnwindSafe(OutputStreamBuilder::open_default_stream)) {
        Ok(Ok(mut stream)) => {
            stream.log_on_drop(false);
            Some(stream)
        }
        Ok(Err(e)) => {
            crate::storage::append_diag_log(&format!("WASAPI open_default_stream error: {e}"));
            None
        }
        Err(payload) => {
            let msg = panic_payload_to_string(payload);
            crate::storage::append_diag_log(&format!("WASAPI open_default_stream panic: {msg}"));
            None
        }
    }
}

#[derive(Debug, Clone, Default)]
pub struct PlayerSnapshot {
    pub current_track: Option<Track>,
    pub queue: Vec<Track>,
    pub current_index: usize,
    pub is_playing: bool,
    pub is_buffering: bool,
    pub is_starting_wave: bool,
    pub position: f64,
    pub duration: f64,
    pub volume: f32,
    pub crossfade_secs: f32,
    pub active_wave_mode: Option<String>,
    pub active_wave_label: Option<String>,
    pub state_rev: u64,
}

impl PlayerSnapshot {
    pub fn to_connect_state(&self) -> ConnectStatePayload {
        let max_q = 50usize;
        let slice_start = if self.queue.len() > max_q {
            self.current_index
                .saturating_sub(10)
                .min(self.queue.len() - max_q)
        } else {
            0
        };
        let slice_end = (slice_start + max_q).min(self.queue.len());
        let q_slice = self.queue[slice_start..slice_end].to_vec();
        let local_idx = if q_slice.is_empty() {
            0
        } else {
            self.current_index
                .saturating_sub(slice_start)
                .min(q_slice.len() - 1)
        };
        ConnectStatePayload {
            track: self.current_track.clone(),
            queue: q_slice,
            queue_index: local_idx,
            is_playing: self.is_playing,
            is_buffering: self.is_buffering,
            position: self.position,
            duration: if self.duration > 0.0 {
                self.duration
            } else {
                self.current_track.as_ref().map(|t| t.duration_s as f64).unwrap_or(0.0)
            },
            volume: self.volume as f64,
            active_wave_mode: self.active_wave_mode.clone(),
        }
    }
}

enum DeckCmd {
    LoadDecoded {
        gen: u64,
        bytes: Arc<Vec<u8>>,
        seek_secs: f64,
        crossfade_secs: f32,
        should_play: bool,
        fallback_duration: f64,
    },
    Play,
    Pause,
    Seek(f64),
    SetVolume(f32),
    Stop,
}

struct ActiveCrossfade {
    started_at: Instant,
    duration_secs: f32,
}

#[derive(Clone)]
pub struct AudioEngine {
    inner: Arc<AudioInner>,
}

struct AudioInner {
    api: ApiClient,
    rt: tokio::runtime::Handle,
    snapshot: RwLock<PlayerSnapshot>,
    deck_tx: mpsc::Sender<DeckCmd>,
    eq: Arc<EqShared>,
    load_gen: AtomicU64,
    wave_gen: AtomicU64,
    consecutive_failures: AtomicU32,
    prebuf: Mutex<HashMap<String, Arc<Vec<u8>>>>,
    wave_refill_lock: tokio::sync::Mutex<()>,
    wave_refill_busy: AtomicBool,
    repaint_cb: RwLock<Option<Arc<dyn Fn() + Send + Sync>>>,
    state_notify: tokio::sync::Notify,
    toast_cb: RwLock<Option<Arc<dyn Fn(String) + Send + Sync>>>,
}

fn insert_track_next(queue: &mut Vec<Track>, current_index: usize, track: Track) -> bool {
    if queue.is_empty() {
        queue.push(track);
        return true;
    }
    let cur = current_index.min(queue.len() - 1);
    let key = track.unique_key();
    if queue[cur].unique_key() == key {
        return false;
    }
    let mut i = cur + 1;
    while i < queue.len() {
        if queue[i].unique_key() == key {
            queue.remove(i);
        } else {
            i += 1;
        }
    }
    let ins = (cur + 1).min(queue.len());
    queue.insert(ins, track);
    true
}

impl AudioEngine {
    pub fn new(
        api: ApiClient,
        rt: tokio::runtime::Handle,
        init_volume: f32,
        init_crossfade: f32,
        init_eq: EqState,
    ) -> Self {
        let (deck_tx, deck_rx) = mpsc::channel::<DeckCmd>();
        let snap = PlayerSnapshot {
            volume: init_volume.clamp(0.0, 1.0),
            crossfade_secs: init_crossfade.clamp(0.0, 8.0),
            ..Default::default()
        };
        let inner = Arc::new(AudioInner {
            api,
            rt,
            snapshot: RwLock::new(snap),
            deck_tx,
            eq: Arc::new(EqShared::new(init_eq)),
            load_gen: AtomicU64::new(0),
            wave_gen: AtomicU64::new(0),
            consecutive_failures: AtomicU32::new(0),
            prebuf: Mutex::new(HashMap::new()),
            wave_refill_lock: tokio::sync::Mutex::new(()),
            wave_refill_busy: AtomicBool::new(false),
            repaint_cb: RwLock::new(None),
            state_notify: tokio::sync::Notify::new(),
            toast_cb: RwLock::new(None),
        });

        let engine = Self { inner: inner.clone() };
        let engine_for_thread = engine.clone();
        std::thread::Builder::new()
            .name("fw-audio-wasapi".into())
            .spawn(move || audio_thread_loop(engine_for_thread, deck_rx))
            .expect("spawn audio thread");

        engine
    }

    fn read_snap(&self) -> RwLockReadGuard<'_, PlayerSnapshot> {
        self.inner.snapshot.read().unwrap_or_else(|e| e.into_inner())
    }

    fn write_snap(&self) -> RwLockWriteGuard<'_, PlayerSnapshot> {
        self.inner.snapshot.write().unwrap_or_else(|e| e.into_inner())
    }

    pub fn set_repaint_callback(&self, cb: Arc<dyn Fn() + Send + Sync>) {
        let mut g = self.inner.repaint_cb.write().unwrap_or_else(|e| e.into_inner());
        *g = Some(cb);
    }

    pub fn set_toast_callback(&self, cb: Arc<dyn Fn(String) + Send + Sync>) {
        let mut g = self.inner.toast_cb.write().unwrap_or_else(|e| e.into_inner());
        *g = Some(cb);
    }

    pub fn eq_state(&self) -> EqState {
        self.inner.eq.snapshot()
    }

    pub fn eq_enabled(&self) -> bool {
        self.inner.eq.is_enabled()
    }

    fn persist_eq_settings(&self) {
        let st = self.inner.eq.snapshot();
        let mut s = self.inner.api.storage.load_settings();
        s.eq_enabled = st.enabled;
        s.eq_preset = st.preset;
        s.eq_bands = st.bands;
        self.inner.api.storage.save_settings(&s);
        self.notify_ui(false);
    }

    pub fn set_eq_enabled(&self, enabled: bool) {
        self.inner.eq.set_enabled(enabled);
        self.persist_eq_settings();
    }

    pub fn set_eq_band(&self, idx: usize, db: f32) {
        self.inner.eq.set_band(idx, db);
        self.persist_eq_settings();
    }

    pub fn apply_eq_preset(&self, id: &str) {
        self.inner.eq.apply_preset(id);
        self.persist_eq_settings();
    }

    pub fn reset_eq(&self) {
        self.inner.eq.reset();
        self.persist_eq_settings();
    }

    pub fn state_notify(&self) -> &tokio::sync::Notify {
        &self.inner.state_notify
    }

    fn notify_ui(&self, structural: bool) {
        if structural {
            let mut g = self.write_snap();
            g.state_rev = g.state_rev.wrapping_add(1);
            drop(g);
            self.inner.state_notify.notify_waiters();
        }
        let g = self.inner.repaint_cb.read().unwrap_or_else(|e| e.into_inner());
        if let Some(cb) = g.as_ref() {
            cb();
        }
    }

    fn emit_toast(&self, msg: impl Into<String>) {
        let g = self.inner.toast_cb.read().unwrap_or_else(|e| e.into_inner());
        if let Some(cb) = g.as_ref() {
            cb(msg.into());
        }
    }

    pub fn snapshot(&self) -> PlayerSnapshot {
        self.read_snap().clone()
    }

    pub fn set_volume(&self, vol: f32) {
        let clamped = vol.clamp(0.0, 1.0);
        {
            let mut g = self.write_snap();
            g.volume = clamped;
        }
        let _ = self.inner.deck_tx.send(DeckCmd::SetVolume(clamped));
        let mut st = self.inner.api.storage.load_settings();
        st.volume = clamped;
        self.inner.api.storage.save_settings(&st);
        self.notify_ui(true);
    }

    pub fn set_crossfade(&self, secs: f32) {
        let clamped = secs.clamp(0.0, 8.0);
        {
            let mut g = self.write_snap();
            g.crossfade_secs = clamped;
        }
        let mut st = self.inner.api.storage.load_settings();
        st.crossfade_secs = clamped;
        self.inner.api.storage.save_settings(&st);
        self.notify_ui(true);
    }

    pub fn play(&self, track: Track, list: Option<Vec<Track>>, wave_mode: Option<String>) {
        self.inner.wave_gen.fetch_add(1, Ordering::SeqCst);
        self.inner.consecutive_failures.store(0, Ordering::SeqCst);
        let mut tr = track;
        tr.normalize_paths();
        let tr_key = tr.unique_key();

        let (idx, use_cf) = {
            let mut g = self.write_snap();
            g.is_starting_wave = false;
            if let Some(mut l) = list {
                if !l.is_empty() {
                    for x in &mut l {
                        x.normalize_paths();
                    }
                    let found = l.iter().position(|x| x.unique_key() == tr_key).unwrap_or(0);
                    g.queue = l;
                    g.current_index = found;
                }
            } else if g.queue.is_empty() {
                g.queue = vec![tr.clone()];
                g.current_index = 0;
            } else if let Some(found) = g.queue.iter().position(|x| x.unique_key() == tr_key) {
                g.current_index = found;
            } else {
                let ins = (g.current_index + 1).min(g.queue.len());
                g.queue.insert(ins, tr.clone());
                g.current_index = ins;
            }
            if wave_mode.is_none() {
                g.active_wave_label = None;
            }
            g.active_wave_mode = wave_mode;
            let cf = if g.is_playing && g.crossfade_secs > 0.0 { 0.35 } else { 0.0 };
            (g.current_index, cf)
        };

        self.start_index(idx, 0.0, use_cf, true);
    }

    pub fn play_shuffled(&self, mut list: Vec<Track>) {
        if list.is_empty() {
            return;
        }
        let mut rng = rand::thread_rng();
        list.shuffle(&mut rng);
        let first = list[0].clone();
        self.play(first, Some(list), None);
    }

    pub fn play_next(&self, mut track: Track) -> bool {
        track.normalize_paths();
        let next_idx = {
            let mut g = self.write_snap();
            if g.queue.is_empty() {
                drop(g);
                self.play(track, None, None);
                return true;
            }
            let cur_idx = g.current_index;
            if !insert_track_next(&mut g.queue, cur_idx, track) {
                return false;
            }
            let cur = g.current_index.min(g.queue.len() - 1);
            (cur + 1).min(g.queue.len() - 1)
        };
        self.prebuffer_upcoming(next_idx);
        self.notify_ui(true);
        true
    }

    pub fn shuffle_queue_keeping_current(&self) -> usize {
        let (shuffled_count, next_idx) = {
            let mut g = self.write_snap();
            if g.queue.len() <= 1 {
                return 0;
            }
            let cur = g.current_index.min(g.queue.len() - 1);
            let mut rng = rand::thread_rng();
            let count = shuffle_queue_tail(&mut g.queue, cur, &mut rng);
            g.current_index = 0;
            (count, 1usize)
        };
        self.prebuffer_upcoming(next_idx);
        self.notify_ui(true);
        shuffled_count
    }

    pub fn apply_remote_transfer(
        &self,
        mut queue: Vec<Track>,
        index: usize,
        position: f64,
        should_play: bool,
        wave_mode: Option<String>,
    ) {
        if queue.is_empty() {
            return;
        }
        self.inner.wave_gen.fetch_add(1, Ordering::SeqCst);
        self.inner.consecutive_failures.store(0, Ordering::SeqCst);
        for t in &mut queue {
            t.normalize_paths();
        }
        let clamped_idx = index.min(queue.len() - 1);
        {
            let mut g = self.write_snap();
            g.queue = queue;
            g.current_index = clamped_idx;
            g.is_starting_wave = false;
            if wave_mode.is_none() {
                g.active_wave_label = None;
            }
            g.active_wave_mode = wave_mode;
        }
        self.start_index(clamped_idx, position.max(0.0), 0.0, should_play);
    }

    pub fn start_wave(&self, mode: String, seed_artist: String, seed_title: String, success_toast: Option<String>) {
        let wgen = self.inner.wave_gen.fetch_add(1, Ordering::SeqCst) + 1;
        self.inner.consecutive_failures.store(0, Ordering::SeqCst);
        let wave_label = format_wave_label(&mode, &seed_artist, &seed_title);
        let use_cf = {
            let mut g = self.write_snap();
            g.is_starting_wave = true;
            if g.current_track.is_none() {
                g.is_buffering = true;
            }
            if g.is_playing && g.crossfade_secs > 0.0 { 0.35 } else { 0.0 }
        };
        if !seed_artist.trim().is_empty() {
            self.emit_toast(format!("Подбираю: {wave_label}..."));
        } else {
            self.emit_toast(format!("Запускаю: {wave_label}..."));
        }
        self.notify_ui(true);

        let engine = self.clone();
        self.inner.rt.spawn(async move {
            let res = engine.inner.api.next_wave(&mode, &seed_artist, &seed_title, 10).await;
            if engine.inner.wave_gen.load(Ordering::SeqCst) != wgen {
                return;
            }
            {
                let mut g = engine.write_snap();
                g.is_starting_wave = false;
            }
            match res {
                Ok(resp) if !resp.tracks.is_empty() => {
                    let mut tracks = resp.tracks;
                    for t in &mut tracks {
                        t.normalize_paths();
                    }
                    {
                        let mut g = engine.write_snap();
                        g.queue = tracks;
                        g.current_index = 0;
                        g.active_wave_mode = Some(if resp.mode.is_empty() { mode } else { resp.mode });
                        g.active_wave_label = Some(wave_label);
                    }
                    engine.start_index(0, 0.0, use_cf, true);
                    if let Some(msg) = success_toast {
                        engine.emit_toast(msg);
                    }
                }
                Ok(_) => {
                    {
                        let mut g = engine.write_snap();
                        g.is_buffering = false;
                    }
                    engine.emit_toast("Волна пока пустая — попробуй ещё раз");
                    engine.notify_ui(true);
                }
                Err(e) => {
                    {
                        let mut g = engine.write_snap();
                        g.is_buffering = false;
                    }
                    engine.emit_toast(e);
                    engine.notify_ui(true);
                }
            }
        });
    }

    pub fn toggle_play_pause(&self) {
        let is_playing = self.snapshot().is_playing;
        if is_playing {
            self.pause();
        } else {
            self.resume();
        }
    }

    pub fn pause(&self) {
        {
            let mut g = self.write_snap();
            g.is_playing = false;
            g.is_buffering = false;
        }
        let _ = self.inner.deck_tx.send(DeckCmd::Pause);
        self.notify_ui(true);
    }

    pub fn resume(&self) {
        let has_track = self.read_snap().current_track.is_some();
        if !has_track {
            return;
        }
        {
            let mut g = self.write_snap();
            g.is_playing = true;
        }
        let _ = self.inner.deck_tx.send(DeckCmd::Play);
        self.notify_ui(true);
    }

    pub fn stop(&self) {
        {
            let mut g = self.write_snap();
            g.is_playing = false;
            g.is_buffering = false;
            g.position = 0.0;
        }
        let _ = self.inner.deck_tx.send(DeckCmd::Stop);
        self.notify_ui(true);
    }

    pub fn seek(&self, secs: f64) {
        let clamped = {
            let mut g = self.write_snap();
            let c = secs.clamp(0.0, g.duration.max(1.0));
            g.position = c;
            c
        };
        let _ = self.inner.deck_tx.send(DeckCmd::Seek(clamped));
        self.notify_ui(true);
    }

    pub fn next_track(&self) {
        self.inner.consecutive_failures.store(0, Ordering::SeqCst);
        let snap = self.snapshot();
        if snap.queue.is_empty() {
            return;
        }
        let cf = if snap.is_playing && snap.crossfade_secs > 0.0 { 0.35 } else { 0.0 };
        self.advance_internal(cf);
    }

    pub fn previous_track(&self) {
        self.inner.consecutive_failures.store(0, Ordering::SeqCst);
        let snap = self.snapshot();
        if snap.position > 4.0 {
            self.seek(0.0);
            return;
        }
        if snap.queue.is_empty() {
            return;
        }
        let target = snap.current_index.saturating_sub(1);
        let cf = if snap.is_playing && snap.crossfade_secs > 0.0 { 0.35 } else { 0.0 };
        self.start_index(target, 0.0, cf, true);
    }

    fn advance_internal(&self, crossfade_secs: f32) {
        let (next_idx, wave_mode) = {
            let g = self.read_snap();
            if g.queue.is_empty() {
                return;
            }
            if g.current_index + 1 < g.queue.len() {
                (Some(g.current_index + 1), g.active_wave_mode.clone())
            } else if g.active_wave_mode.is_some() {
                (None, g.active_wave_mode.clone())
            } else {
                (Some(0), None)
            }
        };

        if let Some(idx) = next_idx {
            self.start_index(idx, 0.0, crossfade_secs, true);
            self.maybe_refill_wave();
        } else if let Some(mode) = wave_mode {
            {
                let mut g = self.write_snap();
                g.is_buffering = true;
            }
            self.notify_ui(true);
            let gen_before = self.inner.load_gen.load(Ordering::SeqCst);
            let engine = self.clone();
            self.inner.rt.spawn(async move {
                // Wait for any in-flight background wave refill, and refill if queue still has no next item
                let has_next = engine.ensure_wave_next(&mode).await;
                if engine.inner.load_gen.load(Ordering::SeqCst) != gen_before {
                    return;
                }
                if has_next {
                    let next_i = {
                        let g = engine.read_snap();
                        if g.current_index + 1 < g.queue.len() {
                            Some(g.current_index + 1)
                        } else {
                            None
                        }
                    };
                    if let Some(i) = next_i {
                        engine.start_index(i, 0.0, crossfade_secs, true);
                        return;
                    }
                }
                {
                    let mut g = engine.write_snap();
                    g.is_buffering = false;
                    g.is_playing = false;
                }
                engine.emit_toast("Не удалось подгрузить продолжение Волны");
                engine.notify_ui(true);
            });
        }
    }

    fn handle_track_failure(&self, gen: u64, should_play: bool, err: String) {
        if self.inner.load_gen.load(Ordering::SeqCst) != gen {
            return;
        }
        let fails = self.inner.consecutive_failures.fetch_add(1, Ordering::SeqCst) + 1;
        let can_skip = should_play && fails <= 6 && {
            let g = self.read_snap();
            g.queue.len() > 1 || g.active_wave_mode.is_some()
        };
        if can_skip {
            let delay_ms = match fails {
                1..=2 => 350,
                3..=4 => 1200,
                _ => 2500,
            };
            self.emit_toast(format!("{err} — включаю следующий"));
            let engine = self.clone();
            self.inner.rt.spawn(async move {
                tokio::time::sleep(Duration::from_millis(delay_ms)).await;
                if engine.inner.load_gen.load(Ordering::SeqCst) == gen {
                    engine.advance_internal(0.0);
                }
            });
        } else {
            {
                let mut g = self.write_snap();
                g.is_buffering = false;
                g.is_playing = false;
            }
            self.emit_toast(err);
            self.notify_ui(true);
        }
    }

    fn start_index(&self, idx: usize, initial_seek: f64, crossfade_secs: f32, should_play: bool) {
        let track = {
            let mut g = self.write_snap();
            if idx >= g.queue.len() {
                return;
            }
            g.current_index = idx;
            let tr = g.queue[idx].clone();
            g.current_track = Some(tr.clone());
            g.position = initial_seek;
            g.duration = tr.duration_s.max(0) as f64;
            g.is_playing = should_play;
            g.is_buffering = true;
            tr
        };
        self.notify_ui(true);

        let gen = self.inner.load_gen.fetch_add(1, Ordering::SeqCst) + 1;
        let key = track.unique_key();

        // Check in-memory rolling prebuffer first (<5ms start!)
        let prebuffered = self
            .inner
            .prebuf
            .lock()
            .ok()
            .and_then(|m| m.get(&key).cloned());

        let engine = self.clone();
        self.inner.rt.spawn(async move {
            let bytes_res = if let Some(b) = prebuffered {
                Ok(b)
            } else {
                engine
                    .inner
                    .api
                    .fetch_audio_bytes(&track)
                    .await
                    .map(|(b, _)| Arc::new(b))
            };

            if engine.inner.load_gen.load(Ordering::SeqCst) != gen {
                return;
            }

            match bytes_res {
                Ok(bytes) => {
                    let fallback_dur = track.duration_s.max(0) as f64;
                    let send_ok = engine
                        .inner
                        .deck_tx
                        .send(DeckCmd::LoadDecoded {
                            gen,
                            bytes,
                            seek_secs: initial_seek,
                            crossfade_secs,
                            should_play,
                            fallback_duration: fallback_dur,
                        })
                        .is_ok();
                    if !send_ok {
                        crate::storage::append_diag_log("deck_tx closed while sending LoadDecoded");
                        engine.handle_track_failure(gen, should_play, "Аудиопоток недоступен".into());
                        return;
                    }
                    // Save current track cover to a single local file for Windows SMTC thumbnail
                    engine.cache_smtc_cover(&track).await;
                    // Record play event + prefetch & prebuffer upcoming tracks
                    engine.inner.api.record_play_event(&track).await;
                    engine.maybe_refill_wave();
                    engine.prebuffer_upcoming(idx + 1);
                }
                Err(err) => {
                    engine.handle_track_failure(gen, should_play, err);
                }
            }
        });
    }

    async fn cache_smtc_cover(&self, track: &Track) {
        let dst = self.inner.api.storage.data_dir.join("now_playing_cover.jpg");
        let key = track.unique_key();
        if let Some(local) = self.inner.api.storage.find_local_cover(&key) {
            let _ = std::fs::copy(local, dst);
            self.notify_ui(true);
            return;
        }
        if let Some(bytes) = self.inner.api.fetch_cover_bytes(&track.cover_proxy_path).await {
            let _ = std::fs::write(dst, bytes);
            self.notify_ui(true);
        }
    }

    pub fn smtc_cover_path(&self) -> Option<std::path::PathBuf> {
        let p = self.inner.api.storage.data_dir.join("now_playing_cover.jpg");
        if p.is_file() { Some(p) } else { None }
    }

    fn prebuffer_upcoming(&self, start_idx: usize) {
        let (targets, cur_key) = {
            let g = self.read_snap();
            let cur = g.current_track.as_ref().map(|t| t.unique_key());
            // Keep prebuffer polite: 1 upcoming track so the server never gets flooded during playback
            let end = (start_idx + 1).min(g.queue.len());
            let list = if start_idx < g.queue.len() {
                g.queue[start_idx..end].to_vec()
            } else {
                Vec::new()
            };
            (list, cur)
        };
        if targets.is_empty() {
            return;
        }
        let gen_snap = self.inner.load_gen.load(Ordering::SeqCst);
        let engine = self.clone();
        self.inner.rt.spawn(async move {
            // Brief delay so current track playback & Connect state sync settle cleanly first
            tokio::time::sleep(Duration::from_millis(1500)).await;
            if engine.inner.load_gen.load(Ordering::SeqCst) != gen_snap {
                return;
            }
            engine.inner.api.prefetch_tracks(&targets).await;
            let keep: HashSet<String> = targets
                .iter()
                .map(|t| t.unique_key())
                .chain(cur_key.into_iter())
                .collect();
            if let Ok(mut m) = engine.inner.prebuf.lock() {
                m.retain(|k, _| keep.contains(k));
            }
            for tr in targets {
                if engine.inner.load_gen.load(Ordering::SeqCst) != gen_snap {
                    return;
                }
                let k = tr.unique_key();
                if engine.inner.api.storage.find_local_audio(&k).is_some() {
                    continue;
                }
                let already = engine.inner.prebuf.lock().ok().map(|m| m.contains_key(&k)).unwrap_or(false);
                if already {
                    continue;
                }
                if let Ok((bytes, _)) = engine.inner.api.fetch_audio_bytes(&tr).await {
                    if let Ok(mut m) = engine.inner.prebuf.lock() {
                        if m.len() >= 2 {
                            if let Some(evict) = m.keys().find(|ek| !keep.contains(*ek)).cloned() {
                                m.remove(&evict);
                            }
                        }
                        m.insert(k, Arc::new(bytes));
                    }
                }
            }
        });
    }

    fn maybe_refill_wave(&self) {
        let mode = {
            let g = self.read_snap();
            if g.queue.len().saturating_sub(g.current_index) > 4 {
                return;
            }
            g.active_wave_mode.clone()
        };
        if let Some(m) = mode {
            if self.inner.wave_refill_busy.swap(true, Ordering::SeqCst) {
                return;
            }
            let engine = self.clone();
            self.inner.rt.spawn(async move {
                let _guard = engine.inner.wave_refill_lock.lock().await;
                let _ = engine.refill_wave_locked(&m).await;
                engine.inner.wave_refill_busy.store(false, Ordering::SeqCst);
            });
        }
    }

    async fn ensure_wave_next(&self, mode: &str) -> bool {
        let _guard = self.inner.wave_refill_lock.lock().await;
        {
            let g = self.read_snap();
            if g.current_index + 1 < g.queue.len() {
                return true;
            }
        }
        if self.refill_wave_locked(mode).await {
            return true;
        }
        // One retry after 2s in case server had a transient hiccup
        tokio::time::sleep(Duration::from_secs(2)).await;
        self.refill_wave_locked(mode).await
    }

    async fn refill_wave_locked(&self, mode: &str) -> bool {
        let res = self.inner.api.next_wave(mode, "", "", 10).await;
        let mut added = false;
        if let Ok(resp) = res {
            let mut g = self.write_snap();
            let mut seen: HashSet<String> = g.queue.iter().map(|t| t.unique_key()).collect();
            for mut tr in resp.tracks {
                tr.normalize_paths();
                let k = tr.unique_key();
                if seen.insert(k) {
                    g.queue.push(tr);
                    added = true;
                }
            }
        }
        if added {
            self.notify_ui(true);
        }
        added
    }
}

struct AudioThreadState {
    output_stream: Option<OutputStream>,
    current_device_name: Option<String>,
    last_device_check: Instant,
    active_bytes: Option<Arc<Vec<u8>>>,
    active_sink: Option<Sink>,
    outgoing_sink: Option<Sink>,
    crossfade: Option<ActiveCrossfade>,
    crossfade_triggered: bool,
    crossfade_triggered_at: Option<Instant>,
    active_duration: f64,
    seek_offset_secs: f64,
    current_vol: f32,
    buffering_since: Option<(u64, Instant)>,
}

impl AudioThreadState {
    fn new(init_vol: f32) -> Self {
        let dev_name = current_default_output_name();
        let stream = open_output_stream();
        Self {
            current_device_name: if stream.is_some() { dev_name } else { None },
            output_stream: stream,
            last_device_check: Instant::now(),
            active_bytes: None,
            active_sink: None,
            outgoing_sink: None,
            crossfade: None,
            crossfade_triggered: false,
            crossfade_triggered_at: None,
            active_duration: 0.0,
            seek_offset_secs: 0.0,
            current_vol: init_vol,
            buffering_since: None,
        }
    }

    fn reset_after_panic(&mut self) {
        if let Some(old_out) = self.outgoing_sink.take() {
            let _ = catch_unwind(AssertUnwindSafe(move || old_out.stop()));
        }
        if let Some(old_act) = self.active_sink.take() {
            let _ = catch_unwind(AssertUnwindSafe(move || old_act.stop()));
        }
        self.crossfade = None;
        self.crossfade_triggered = false;
        self.crossfade_triggered_at = None;
        self.buffering_since = None;
        self.output_stream = None;
        let dev_name = current_default_output_name();
        let stream = open_output_stream();
        self.current_device_name = if stream.is_some() { dev_name } else { None };
        self.output_stream = stream;
    }

    fn check_and_rebind_output_device(&mut self, engine: &AudioEngine) {
        if self.last_device_check.elapsed() < Duration::from_millis(500) {
            return;
        }
        self.last_device_check = Instant::now();
        let latest = current_default_output_name();
        if !should_rebind_output_device(&self.current_device_name, &latest, self.output_stream.is_some()) {
            return;
        }

        let snap = engine.snapshot();
        let was_playing = snap.is_playing && !snap.is_buffering;
        let resume_pos = if let Some(ref s) = self.active_sink {
            if !s.empty() {
                (s.get_pos().as_secs_f64() + self.seek_offset_secs).max(0.0)
            } else {
                snap.position.max(0.0)
            }
        } else {
            snap.position.max(0.0)
        };

        if let Some(old_out) = self.outgoing_sink.take() {
            let _ = catch_unwind(AssertUnwindSafe(move || old_out.stop()));
        }
        if let Some(old_act) = self.active_sink.take() {
            let _ = catch_unwind(AssertUnwindSafe(move || old_act.stop()));
        }
        self.crossfade = None;
        self.output_stream = None;

        let new_stream = open_output_stream();
        if new_stream.is_none() {
            self.current_device_name = None;
            return;
        }
        self.output_stream = new_stream;
        self.current_device_name = latest;

        if snap.current_track.is_some() && !snap.is_buffering {
            if let (Some(ref stream), Some(ref bytes)) = (&self.output_stream, &self.active_bytes) {
                if let Ok(decoder) = decode_audio_bytes(bytes.clone()) {
                    let new_sink = Sink::connect_new(stream.mixer());
                    new_sink.append(EqSource::new(decoder, engine.inner.eq.clone()));
                    new_sink.set_volume(self.current_vol);
                    self.seek_offset_secs = 0.0;
                    if resume_pos > 0.3 {
                        let _ = new_sink.try_seek(Duration::from_secs_f64(resume_pos));
                    }
                    if !was_playing {
                        new_sink.pause();
                    }
                    self.active_sink = Some(new_sink);
                    return;
                }
            }
            if was_playing {
                engine.start_index(snap.current_index, resume_pos, 0.0, true);
            }
        }
    }

    fn handle_cmd(&mut self, engine: &AudioEngine, cmd: DeckCmd) {
        match cmd {
            DeckCmd::LoadDecoded {
                gen,
                bytes,
                seek_secs,
                crossfade_secs,
                should_play,
                fallback_duration,
            } => {
                if engine.inner.load_gen.load(Ordering::SeqCst) != gen {
                    return;
                }
                if self.output_stream.is_none() {
                    let dev_name = current_default_output_name();
                    let stream = open_output_stream();
                    self.current_device_name = if stream.is_some() { dev_name } else { None };
                    self.output_stream = stream;
                }
                let Some(ref stream) = self.output_stream else {
                    engine.handle_track_failure(
                        gen,
                        should_play,
                        "Аудиоустройство Windows недоступно".into(),
                    );
                    return;
                };

                let bytes_keep = bytes.clone();
                let decoder = match decode_audio_bytes(bytes) {
                    Ok(d) => d,
                    Err(err_msg) => {
                        engine.handle_track_failure(gen, should_play, err_msg);
                        return;
                    }
                };

                let real_dur = catch_unwind(AssertUnwindSafe(|| decoder.total_duration()))
                    .ok()
                    .flatten()
                    .map(|d| d.as_secs_f64())
                    .filter(|d| d.is_finite() && *d > 1.0)
                    .unwrap_or(fallback_duration);

                let new_sink = Sink::connect_new(stream.mixer());
                new_sink.append(EqSource::new(decoder, engine.inner.eq.clone()));
                if seek_secs > 0.5 {
                    let _ = new_sink.try_seek(Duration::from_secs_f64(seek_secs));
                }

                // Drop any old outgoing sink
                if let Some(old_out) = self.outgoing_sink.take() {
                    old_out.stop();
                }

                let use_cf = should_play
                    && crossfade_secs >= 0.2
                    && self
                        .active_sink
                        .as_ref()
                        .is_some_and(|s| !s.empty() && !s.is_paused());

                if use_cf {
                    self.outgoing_sink = self.active_sink.take();
                    new_sink.set_volume(0.0);
                    self.crossfade = Some(ActiveCrossfade {
                        started_at: Instant::now(),
                        duration_secs: crossfade_secs,
                    });
                } else {
                    if let Some(old) = self.active_sink.take() {
                        old.stop();
                    }
                    self.crossfade = None;
                    new_sink.set_volume(self.current_vol);
                }

                if !should_play {
                    new_sink.pause();
                }

                self.active_bytes = Some(bytes_keep);
                self.active_sink = Some(new_sink);
                self.active_duration = real_dur;
                self.seek_offset_secs = 0.0;
                self.crossfade_triggered = false;
                self.crossfade_triggered_at = None;
                self.buffering_since = None;
                engine.inner.consecutive_failures.store(0, Ordering::SeqCst);

                {
                    let mut g = engine.write_snap();
                    g.duration = real_dur;
                    g.position = seek_secs;
                    g.is_buffering = false;
                    g.is_playing = should_play;
                }
                engine.notify_ui(true);
            }
            DeckCmd::Play => {
                if let Some(ref s) = self.active_sink {
                    if s.empty() {
                        let snap = engine.snapshot();
                        if !snap.is_buffering && snap.current_track.is_some() {
                            engine.start_index(snap.current_index, snap.position, 0.0, true);
                        }
                    } else {
                        s.set_volume(self.current_vol);
                        s.play();
                    }
                } else {
                    let snap = engine.snapshot();
                    if !snap.is_buffering && snap.current_track.is_some() {
                        engine.start_index(snap.current_index, snap.position, 0.0, true);
                    }
                }
            }
            DeckCmd::Pause => {
                if let Some(old_out) = self.outgoing_sink.take() {
                    old_out.stop();
                }
                self.crossfade = None;
                self.buffering_since = None;
                if let Some(ref s) = self.active_sink {
                    s.pause();
                }
            }
            DeckCmd::Seek(secs) => {
                if let Some(ref s) = self.active_sink {
                    if s.try_seek(Duration::from_secs_f64(secs)).is_ok() {
                        self.seek_offset_secs = 0.0;
                    } else {
                        self.seek_offset_secs = secs - s.get_pos().as_secs_f64();
                    }
                }
            }
            DeckCmd::SetVolume(v) => {
                self.current_vol = v.clamp(0.0, 1.0);
                if self.crossfade.is_none() {
                    if let Some(ref s) = self.active_sink {
                        s.set_volume(self.current_vol);
                    }
                }
            }
            DeckCmd::Stop => {
                if let Some(old_out) = self.outgoing_sink.take() {
                    old_out.stop();
                }
                if let Some(old_act) = self.active_sink.take() {
                    old_act.stop();
                }
                self.active_bytes = None;
                self.crossfade = None;
                self.buffering_since = None;
            }
        }
    }

    fn tick(&mut self, engine: &AudioEngine) {
        // Seamlessly follow Windows default audio output switches (headphones <-> speakers)
        self.check_and_rebind_output_device(engine);

        // Step active equal-power crossfade
        if let Some(ref cf) = self.crossfade {
            let p = (cf.started_at.elapsed().as_secs_f32() / cf.duration_secs.max(0.05)).clamp(0.0, 1.0);
            let angle = p * std::f32::consts::FRAC_PI_2;
            if let Some(ref out_s) = self.outgoing_sink {
                out_s.set_volume(angle.cos() * self.current_vol);
            }
            if let Some(ref in_s) = self.active_sink {
                in_s.set_volume(angle.sin() * self.current_vol);
            }
            if p >= 1.0 {
                if let Some(old_out) = self.outgoing_sink.take() {
                    old_out.stop();
                }
                if let Some(ref in_s) = self.active_sink {
                    in_s.set_volume(self.current_vol);
                }
                self.crossfade = None;
            }
        }

        let snap = engine.snapshot();
        let cur_gen = engine.inner.load_gen.load(Ordering::SeqCst);

        // Buffering stall watchdog: never stay frozen in is_buffering forever
        if snap.is_playing && snap.is_buffering && !snap.is_starting_wave {
            match self.buffering_since {
                Some((g, started)) if g == cur_gen => {
                    if started.elapsed() > Duration::from_secs(90) {
                        crate::storage::append_diag_log(&format!(
                            "buffering stall watchdog triggered (>90s) on gen={cur_gen}"
                        ));
                        self.buffering_since = None;
                        engine.handle_track_failure(cur_gen, true, "Таймаут загрузки трека".into());
                    }
                }
                _ => {
                    self.buffering_since = Some((cur_gen, Instant::now()));
                }
            }
            return;
        } else {
            self.buffering_since = None;
        }

        // Update playback position & trigger crossfade / next track
        if let Some(ref s) = self.active_sink {
            if snap.is_playing && !snap.is_buffering {
                if s.empty() {
                    let stalled = self.crossfade_triggered
                        && self
                            .crossfade_triggered_at
                            .is_some_and(|t| t.elapsed() > Duration::from_secs(5));
                    if !self.crossfade_triggered || stalled {
                        self.crossfade_triggered = true;
                        self.crossfade_triggered_at = Some(Instant::now());
                        engine.advance_internal(0.0);
                    }
                } else {
                    let pos = (s.get_pos().as_secs_f64() + self.seek_offset_secs).max(0.0);
                    let cf_cfg = {
                        let mut g = engine.write_snap();
                        g.position = if self.active_duration > 0.0 {
                            pos.min(self.active_duration)
                        } else {
                            pos
                        };
                        g.crossfade_secs
                    };
                    if cf_cfg >= 1.0
                        && !self.crossfade_triggered
                        && self.active_duration > (cf_cfg as f64 + 6.0)
                        && pos > 1.0
                        && (self.active_duration - pos) <= cf_cfg as f64
                    {
                        self.crossfade_triggered = true;
                        self.crossfade_triggered_at = Some(Instant::now());
                        engine.advance_internal(cf_cfg);
                    }
                }
            }
        }
    }
}

fn format_wave_label(mode: &str, seed_artist: &str, seed_title: &str) -> String {
    let a = seed_artist.trim();
    let t = seed_title.trim();
    if !a.is_empty() && !t.is_empty() {
        return format!("Волна: {a} — {t}");
    }
    if !a.is_empty() {
        return format!("Волна: {a}");
    }
    match mode.trim() {
        "balance:drive" => "Волна: Драйв".into(),
        "balance:chill" => "Волна: Чилл".into(),
        "balance:deep" => "Волна: Ночь".into(),
        "discovery" => "Волна: Открытия".into(),
        "familiar" => "Волна: Любимое".into(),
        "seed" => "Волна по треку".into(),
        _ => "Моя Волна".into(),
    }
}

fn shuffle_queue_tail<R: rand::Rng>(queue: &mut Vec<Track>, current_index: usize, rng: &mut R) -> usize {
    if queue.len() <= 1 {
        return 0;
    }
    let idx = current_index.min(queue.len() - 1);
    let current = queue.remove(idx);
    queue.shuffle(rng);
    let shuffled = queue.len();
    queue.insert(0, current);
    shuffled
}

fn audio_thread_loop(engine: AudioEngine, rx: mpsc::Receiver<DeckCmd>) {
    let mut state = AudioThreadState::new(engine.snapshot().volume);

    loop {
        let poll_timeout = if engine.snapshot().is_playing || state.crossfade.is_some() {
            Duration::from_millis(33)
        } else {
            Duration::from_millis(120)
        };

        let mut cmds = Vec::new();
        match rx.recv_timeout(poll_timeout) {
            Ok(c) => {
                cmds.push(c);
                while let Ok(more) = rx.try_recv() {
                    cmds.push(more);
                }
            }
            Err(mpsc::RecvTimeoutError::Timeout) => {}
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
        }

        for cmd in cmds {
            let res = catch_unwind(AssertUnwindSafe(|| {
                state.handle_cmd(&engine, cmd);
            }));
            if let Err(payload) = res {
                let msg = panic_payload_to_string(payload);
                crate::storage::append_diag_log(&format!("audio_thread cmd panic recovered: {msg}"));
                state.reset_after_panic();
                let cur_gen = engine.inner.load_gen.load(Ordering::SeqCst);
                if engine.snapshot().is_playing {
                    engine.handle_track_failure(cur_gen, true, "Сбой декодирования трека".into());
                }
            }
        }

        let tick_res = catch_unwind(AssertUnwindSafe(|| {
            state.tick(&engine);
        }));
        if let Err(payload) = tick_res {
            let msg = panic_payload_to_string(payload);
            crate::storage::append_diag_log(&format!("audio_thread tick panic recovered: {msg}"));
            state.reset_after_panic();
            let cur_gen = engine.inner.load_gen.load(Ordering::SeqCst);
            if engine.snapshot().is_playing {
                engine.handle_track_failure(cur_gen, true, "Сбой аудиодвижка".into());
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_shuffle_queue_tail_keeps_current_at_front() {
        use rand::SeedableRng;
        let mut q: Vec<Track> = (0..25)
            .map(|i| Track {
                id: i,
                artist: format!("Artist {i}"),
                title: format!("Track {i}"),
                ..Default::default()
            })
            .collect();
        let mut rng = rand::rngs::StdRng::seed_from_u64(42);
        let moved = shuffle_queue_tail(&mut q, 7, &mut rng);
        assert_eq!(moved, 24);
        assert_eq!(q.len(), 25);
        assert_eq!(q[0].id, 7);
        let mut ids: Vec<i64> = q.iter().map(|t| t.id).collect();
        ids.sort();
        assert_eq!(ids, (0..25).collect::<Vec<i64>>());
        assert_ne!(q.iter().skip(1).map(|t| t.id).collect::<Vec<i64>>(), (0..25).filter(|&x| x != 7).collect::<Vec<i64>>());
    }

    #[test]
    fn test_should_rebind_output_device_logic() {
        let spk = Some("Speakers (Realtek)".to_string());
        let hp = Some("Headphones (USB)".to_string());
        assert!(!should_rebind_output_device(&spk, &spk, true));
        assert!(should_rebind_output_device(&spk, &hp, true));
        assert!(should_rebind_output_device(&spk, &None, true));
        assert!(!should_rebind_output_device(&None, &None, false));
        assert!(should_rebind_output_device(&None, &hp, false));
    }

    #[test]
    fn test_format_wave_label() {
        assert_eq!(format_wave_label("seed", "Linkin Park", "Numb"), "Волна: Linkin Park — Numb");
        assert_eq!(format_wave_label("seed", "Kizaru", ""), "Волна: Kizaru");
        assert_eq!(format_wave_label("balance:drive", "", ""), "Волна: Драйв");
        assert_eq!(format_wave_label("balance", "", ""), "Моя Волна");
    }

    #[test]
    fn test_insert_track_next() {
        let mk = |id: i64| Track {
            id,
            artist: format!("Artist {id}"),
            title: format!("Track {id}"),
            ..Default::default()
        };
        let mut empty = Vec::new();
        assert!(insert_track_next(&mut empty, 0, mk(10)));
        assert_eq!(empty.iter().map(|t| t.id).collect::<Vec<_>>(), vec![10]);

        let mut q = vec![mk(1), mk(2), mk(3), mk(4)];
        assert!(!insert_track_next(&mut q, 1, mk(2)));
        assert_eq!(q.iter().map(|t| t.id).collect::<Vec<_>>(), vec![1, 2, 3, 4]);

        assert!(insert_track_next(&mut q, 1, mk(4)));
        assert_eq!(q.iter().map(|t| t.id).collect::<Vec<_>>(), vec![1, 2, 4, 3]);

        assert!(insert_track_next(&mut q, 1, mk(99)));
        assert_eq!(q.iter().map(|t| t.id).collect::<Vec<_>>(), vec![1, 2, 99, 4, 3]);
    }

    #[test]
    fn test_sniff_format_hint() {
        let m4a = include_bytes!("../tests/fixtures/sample_aac_cover.m4a");
        let mp3 = include_bytes!("../tests/fixtures/sample.mp3");
        assert_eq!(sniff_format_hint(m4a), Some("m4a"));
        assert_eq!(sniff_format_hint(mp3), Some("mp3"));
        assert_eq!(sniff_format_hint(b"OggS\x00\x02\x00\x00"), Some("ogg"));
        assert_eq!(sniff_format_hint(b"fLaC\x00\x00\x00\x22"), Some("flac"));
        assert_eq!(sniff_format_hint(b"RIFF\x24\x00\x00\x00WAVE"), Some("wav"));
        assert_eq!(sniff_format_hint(b"random garbage bytes"), None);
    }

    #[test]
    fn test_decode_m4a_aac_with_mjpeg_cover() {
        // Exact container structure that caused rodio 0.20.1 to panic with
        // "Seek errors should not occur during initialization" on SoundCloud tracks
        let raw = include_bytes!("../tests/fixtures/sample_aac_cover.m4a").to_vec();
        let mut dec = decode_audio_bytes(Arc::new(raw)).expect("M4A/AAC+MJPEG must decode cleanly");
        assert_eq!(dec.channels(), 2);
        assert_eq!(dec.sample_rate(), 44_100);
        let dur = dec.total_duration().expect("M4A duration must be present").as_secs_f64();
        assert!(dur >= 0.25 && dur <= 1.0, "unexpected M4A duration: {dur}");
        let sample_count = dec.by_ref().take(4096).count();
        assert_eq!(sample_count, 4096, "M4A decoder must yield PCM samples");
    }

    #[test]
    fn test_decode_mp3_sample() {
        let raw = include_bytes!("../tests/fixtures/sample.mp3").to_vec();
        let mut dec = decode_audio_bytes(Arc::new(raw)).expect("MP3 must decode cleanly");
        assert_eq!(dec.channels(), 2);
        assert_eq!(dec.sample_rate(), 44_100);
        let sample_count = dec.by_ref().take(4096).count();
        assert_eq!(sample_count, 4096, "MP3 decoder must yield PCM samples");
    }

    #[test]
    fn test_decode_corrupt_and_truncated_never_panics() {
        assert!(decode_audio_bytes(Arc::new(Vec::new())).is_err());
        assert!(decode_audio_bytes(Arc::new(vec![0u8; 32])).is_err());
        let mut trunc_mp4 = include_bytes!("../tests/fixtures/sample_aac_cover.m4a")[..128].to_vec();
        trunc_mp4.resize(128, 0);
        assert!(decode_audio_bytes(Arc::new(trunc_mp4)).is_err());
        assert!(decode_audio_bytes(Arc::new(vec![0xAB; 4096])).is_err());
    }
}

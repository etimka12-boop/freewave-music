use crate::api::ApiClient;
use crate::audio::AudioEngine;
use crate::models::{ConnectCommand, Track};
use crate::storage::get_device_name;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;

#[derive(Clone)]
pub struct ConnectReceiver {
    pub device_id: String,
    pub device_name: String,
    online: Arc<AtomicBool>,
    running: Arc<AtomicBool>,
}

impl ConnectReceiver {
    pub fn new(device_id: String) -> Self {
        Self {
            device_id,
            device_name: get_device_name(),
            online: Arc::new(AtomicBool::new(false)),
            running: Arc::new(AtomicBool::new(false)),
        }
    }

    pub fn is_online(&self) -> bool {
        self.online.load(Ordering::Relaxed)
    }

    pub fn start(
        &self,
        rt: &tokio::runtime::Handle,
        api: ApiClient,
        audio: AudioEngine,
        on_toast: Arc<dyn Fn(String) + Send + Sync>,
    ) {
        if self.running.swap(true, Ordering::SeqCst) {
            return;
        }
        let did = self.device_id.clone();
        let dname = self.device_name.clone();
        let online = self.online.clone();
        let running = self.running.clone();

        // Task 1: push state immediately on structural audio changes + 8s heartbeat
        let api_push = api.clone();
        let audio_push = audio.clone();
        let did_push = did.clone();
        let dname_push = dname.clone();
        let online_push = online.clone();
        let running_push = running.clone();
        let toast_push = on_toast.clone();
        rt.spawn(async move {
            let mut consec_err = 0u32;
            loop {
                if !running_push.load(Ordering::Relaxed) {
                    break;
                }
                if !api_push.is_authenticated() {
                    online_push.store(false, Ordering::Relaxed);
                    tokio::time::sleep(Duration::from_secs(2)).await;
                    continue;
                }
                let st = audio_push.snapshot().to_connect_state();
                match api_push.connect_register(&did_push, &dname_push, &st).await {
                    Ok(resp) => {
                        consec_err = 0;
                        online_push.store(true, Ordering::Relaxed);
                        for cmd in resp.commands {
                            exec_command(cmd, &audio_push, &toast_push);
                        }
                    }
                    Err(_) => {
                        consec_err = consec_err.saturating_add(1);
                        if consec_err >= 2 {
                            online_push.store(false, Ordering::Relaxed);
                        }
                    }
                }
                // Wait for next structural state change or periodic 8s heartbeat (server TTL is 90s)
                let wait_secs = if consec_err > 0 { 3 } else { 8 };
                let _ = tokio::time::timeout(
                    Duration::from_secs(wait_secs),
                    audio_push.state_notify().notified(),
                )
                .await;
                // Tiny debounce for slider drags / rapid track skips
                tokio::time::sleep(Duration::from_millis(120)).await;
            }
        });

        // Task 2: instant long-poll for incoming remote commands from iPhone / Android
        let api_poll = api;
        let audio_poll = audio;
        let did_poll = did;
        let dname_poll = dname;
        let online_poll = online;
        let running_poll = running;
        rt.spawn(async move {
            // Give Task 1 a brief head-start to register the device before first poll
            tokio::time::sleep(Duration::from_millis(500)).await;
            let mut backoff_ms = 1000u64;
            let mut consec_err = 0u32;
            while running_poll.load(Ordering::Relaxed) {
                if !api_poll.is_authenticated() {
                    tokio::time::sleep(Duration::from_secs(2)).await;
                    continue;
                }
                let t0 = std::time::Instant::now();
                match api_poll.connect_poll(&did_poll, 20).await {
                    Ok(resp) => {
                        backoff_ms = 1000;
                        consec_err = 0;
                        if !resp.registered {
                            // Server restarted or evicted us — immediately trigger re-register and avoid tight loop
                            let st = audio_poll.snapshot().to_connect_state();
                            if api_poll.connect_register(&did_poll, &dname_poll, &st).await.is_ok() {
                                online_poll.store(true, Ordering::Relaxed);
                            }
                            audio_poll.state_notify().notify_one();
                            tokio::time::sleep(Duration::from_millis(1200)).await;
                            continue;
                        }
                        online_poll.store(true, Ordering::Relaxed);
                        if !resp.commands.is_empty() {
                            for cmd in resp.commands {
                                exec_command(cmd, &audio_poll, &on_toast);
                            }
                            let st = audio_poll.snapshot().to_connect_state();
                            let _ = api_poll.connect_register(&did_poll, &dname_poll, &st).await;
                        } else if t0.elapsed() < Duration::from_millis(1200) {
                            // Safety guard against rapid empty 200 OK returns
                            tokio::time::sleep(Duration::from_millis(1200)).await;
                        }
                    }
                    Err(_) => {
                        consec_err = consec_err.saturating_add(1);
                        if consec_err >= 2 {
                            online_poll.store(false, Ordering::Relaxed);
                        }
                        tokio::time::sleep(Duration::from_millis(backoff_ms)).await;
                        backoff_ms = (backoff_ms * 2).min(8000);
                    }
                }
            }
        });
    }

    pub fn stop(&self, rt: &tokio::runtime::Handle, api: &ApiClient) {
        self.running.store(false, Ordering::SeqCst);
        self.online.store(false, Ordering::Relaxed);
        if api.is_authenticated() {
            let api_c = api.clone();
            let did = self.device_id.clone();
            let _ = rt.block_on(async move {
                let _ = tokio::time::timeout(Duration::from_secs(2), api_c.connect_unregister(&did)).await;
            });
        }
    }
}

fn parse_tracks_from_val(v: Option<&serde_json::Value>) -> Vec<Track> {
    let Some(arr) = v.and_then(|x| x.as_array()) else {
        return Vec::new();
    };
    arr.iter()
        .filter_map(|item| serde_json::from_value::<Track>(item.clone()).ok())
        .filter(|t| !t.title.is_empty() || !t.artist.is_empty() || !t.fingerprint.is_empty())
        .map(|mut t| {
            t.normalize_paths();
            t
        })
        .collect()
}

fn parse_single_track(v: Option<&serde_json::Value>) -> Option<Track> {
    let raw = v?;
    let mut tr = serde_json::from_value::<Track>(raw.clone()).ok()?;
    if tr.title.is_empty() && tr.artist.is_empty() && tr.fingerprint.is_empty() {
        return None;
    }
    tr.normalize_paths();
    Some(tr)
}

fn exec_command(cmd: ConnectCommand, audio: &AudioEngine, on_toast: &Arc<dyn Fn(String) + Send + Sync>) {
    let p = &cmd.payload;
    let src = if cmd.from_device.trim().is_empty() {
        "телефона".to_string()
    } else {
        cmd.from_device.trim().to_string()
    };

    match cmd.action.as_str() {
        "transfer" => {
            let mut queue = parse_tracks_from_val(p.get("queue"));
            let single = parse_single_track(p.get("track"));
            if queue.is_empty() {
                if let Some(s) = single {
                    queue.push(s);
                }
            }
            let idx = p.get("queue_index").and_then(|x| x.as_u64()).unwrap_or(0) as usize;
            let pos = p.get("position").and_then(|x| x.as_f64()).unwrap_or(0.0);
            let should_play = p.get("is_playing").and_then(|x| x.as_bool()).unwrap_or(true);
            let wave_mode = p
                .get("wave_mode")
                .and_then(|x| x.as_str())
                .filter(|s| !s.is_empty())
                .map(|s| s.to_string());
            if !queue.is_empty() {
                audio.apply_remote_transfer(queue, idx, pos, should_play, wave_mode);
                on_toast(format!("Музыка перенесена с {src}"));
            } else if should_play {
                audio.resume();
            }
        }
        "play_track" => {
            let queue = parse_tracks_from_val(p.get("queue"));
            let single = parse_single_track(p.get("track"));
            let wave_mode = p
                .get("wave_mode")
                .and_then(|x| x.as_str())
                .filter(|s| !s.is_empty())
                .map(|s| s.to_string());
            if let Some(tr) = single {
                let list = if queue.is_empty() { None } else { Some(queue) };
                audio.play(tr, list, wave_mode);
            } else if !queue.is_empty() {
                let idx = (p.get("queue_index").and_then(|x| x.as_u64()).unwrap_or(0) as usize)
                    .min(queue.len() - 1);
                let tr = queue[idx].clone();
                audio.play(tr, Some(queue), wave_mode);
            }
        }
        "start_wave" => {
            let mode = p
                .get("mode")
                .and_then(|x| x.as_str())
                .filter(|s| !s.is_empty())
                .unwrap_or("balance")
                .to_string();
            let sa = p.get("seed_artist").and_then(|x| x.as_str()).unwrap_or("").to_string();
            let st = p.get("seed_title").and_then(|x| x.as_str()).unwrap_or("").to_string();
            audio.start_wave(mode, sa, st, Some(format!("Волна запущена с {src}")));
        }
        "play" => audio.resume(),
        "pause" => audio.pause(),
        "toggle" => audio.toggle_play_pause(),
        "next" => audio.next_track(),
        "prev" => audio.previous_track(),
        "seek" => {
            if let Some(pos) = p.get("position").and_then(|x| x.as_f64()) {
                audio.seek(pos);
            }
        }
        "volume" => {
            if let Some(vol) = p.get("volume").and_then(|x| x.as_f64()) {
                audio.set_volume(vol as f32);
            }
        }
        _ => {}
    }
}

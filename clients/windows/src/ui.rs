use crate::api::ApiClient;
use crate::audio::{AudioEngine, PlayerSnapshot};
use crate::connect::ConnectReceiver;
use crate::covers::CoverCache;
use crate::models::*;
use crate::smtc::{SmtcAction, SmtcBridge};
use crate::tray::{self, TrayAction, TrayController};
use egui::{
    Align, Color32, Context, CursorIcon, FontId, Frame, Layout, Margin, RichText, Rounding,
    ScrollArea, Sense, Stroke, TextEdit, Vec2,
};
use std::collections::{HashMap, HashSet};
use std::sync::{mpsc, Arc};
use std::time::{Duration, Instant};

const BG_BASE: Color32 = Color32::from_rgb(10, 11, 16);
const BG_SIDEBAR: Color32 = Color32::from_rgb(14, 15, 22);
const BG_CARD: Color32 = Color32::from_rgb(20, 22, 33);
const BG_CARD_HOVER: Color32 = Color32::from_rgb(28, 31, 46);
const BG_BAR: Color32 = Color32::from_rgb(15, 17, 26);
const BORDER_SUBTLE: Color32 = Color32::from_rgba_premultiplied(255, 255, 255, 26);
const TEXT_PRIMARY: Color32 = Color32::WHITE;
const TEXT_SECONDARY: Color32 = Color32::from_rgb(166, 170, 186);
const BRAND_CORAL: Color32 = Color32::from_rgb(255, 107, 54);
const BRAND_VIOLET: Color32 = Color32::from_rgb(148, 89, 255);
const BRAND_MINT: Color32 = Color32::from_rgb(61, 240, 194);
const HEART_RED: Color32 = Color32::from_rgb(255, 61, 107);

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum TabId {
    Home,
    Library,
    Offline,
    Search,
}

#[derive(Debug, Clone)]
enum DetailView {
    Favorites,
    Playlist(PlaylistSummary),
    Release(ReleaseItem),
    TrackAlbum(Track),
    Artist(ArtistItem),
}

#[derive(Debug, Clone)]
enum ShareModalTarget {
    Track(Track),
    Playlist(PlaylistSummary),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum ImportTab {
    LinkOrCode,
    YandexOAuth,
    FileOrText,
}

pub enum AppEvent {
    ServerChecked(Result<(String, PublicInfoResponse), String>),
    LoginOk(SessionData),
    LoginErr(String),
    HomeLoaded(HomePayload, Vec<PlaylistSummary>),
    HomeErr(String),
    ReleasesLoaded(Vec<ReleaseItem>),
    DetailTracksLoaded(u64, Vec<Track>, Option<ReleaseDetailResponse>, Option<ArtistDetailResponse>),
    DetailErr(u64, String),
    SearchLoaded(u64, SearchPayload),
    SearchErr(u64, String),
    LikeReverted(String, bool, String),
    BatchLikeDone(u64, Vec<String>, Result<BatchFavoritesResponse, String>),
    SavePlaylistDone(u64, Result<SavePlaylistResponse, String>),
    ImportPlaylistDone(Result<ImportPlaylistResponse, String>),
    SyncPlaylistDone(i64, Result<SyncPlaylistResponse, String>),
    ShareUsersLoaded(Result<Vec<ShareableUser>, String>),
    ShareCodeLoaded(i64, String),
    ShareSent(Result<String, String>),
    InboxLoaded(Result<InboxResponse, String>),
    InboxActionDone(Result<(String, bool, Option<i64>), String>),
    OfflineUpdated(Vec<Track>, u64),
    DownloadDone(String, Vec<Track>, u64, bool),
    BatchProgress(Option<(String, usize, usize)>),
    Toast(String),
    Tray(TrayAction),
}

pub struct FreeWaveApp {
    rt: tokio::runtime::Runtime,
    api: ApiClient,
    audio: AudioEngine,
    connect: ConnectReceiver,
    smtc: Arc<std::sync::Mutex<SmtcBridge>>,
    _tray: TrayController,
    main_hwnd: Option<isize>,
    in_tray: bool,
    tray_on_close: bool,
    tray_on_minimize: bool,
    last_saved_geom: Option<(f32, f32, Option<(f32, f32)>)>,
    last_known_geom: Option<(f32, f32, Option<(f32, f32)>)>,
    geom_save_at: Option<Instant>,
    covers: CoverCache,

    ev_tx: mpsc::Sender<AppEvent>,
    ev_rx: mpsc::Receiver<AppEvent>,

    tab: TabId,
    detail: Option<DetailView>,
    detail_gen: u64,
    detail_tracks: Vec<Track>,
    detail_release: Option<ReleaseDetailResponse>,
    detail_artist: Option<ArtistDetailResponse>,
    detail_saved_playlist_id: i64,
    detail_loading: bool,
    detail_error: Option<String>,

    home: Option<HomePayload>,
    playlists: Vec<PlaylistSummary>,
    releases: Vec<ReleaseItem>,
    selected_wave_mode: String,
    online: bool,
    home_loading: bool,
    home_retry_at: Option<Instant>,
    last_home_err: Option<String>,
    batch_like_busy: bool,
    batch_like_gen: u64,
    save_playlist_busy: bool,
    save_playlist_gen: u64,

    offline_tracks: Vec<Track>,
    offline_keys: HashSet<String>,
    offline_bytes: u64,
    downloading_keys: HashSet<String>,
    batch_progress: Option<(String, usize, usize)>,

    liked_map: HashMap<String, bool>,

    search_query: String,
    last_sent_query: String,
    search_gen: u64,
    search_debounce_at: Option<Instant>,
    search_busy: bool,
    search_result: Option<SearchPayload>,

    server_url_input: String,
    server_checking: bool,
    server_ok_name: String,
    server_bot_username: String,
    server_err: Option<String>,
    login_code: String,
    login_busy: bool,
    login_error: Option<String>,

    show_settings: bool,
    show_eq: bool,
    expanded_player: bool,
    artist_picker: Option<Vec<String>>,
    toast: Option<(String, Instant)>,

    // Import, Sync & Social Share/Inbox
    show_import: bool,
    import_tab: ImportTab,
    import_url: String,
    import_title: String,
    import_ym_token: String,
    import_ym_likes: bool,
    import_text: String,
    import_file_path: String,
    import_busy: bool,
    import_err: Option<String>,
    sync_busy: bool,
    sync_prompt_pl_id: Option<i64>,
    sync_ym_token: String,

    share_modal: Option<ShareModalTarget>,
    share_users: Vec<ShareableUser>,
    share_users_loading: bool,
    share_note: String,
    share_filter: String,
    share_code: String,
    share_busy: bool,

    show_inbox: bool,
    inbox_items: Vec<SharedInboxItem>,
    inbox_loading: bool,
    inbox_busy: bool,
    inbox_accepted: HashSet<i64>,

    seeking_pos: Option<f64>,
    last_smtc_rev: Arc<std::sync::atomic::AtomicU64>,
}

impl FreeWaveApp {
    pub fn new(cc: &eframe::CreationContext<'_>, rt: tokio::runtime::Runtime, api: ApiClient) -> Self {
        apply_theme(&cc.egui_ctx);

        let settings = api.storage.load_settings();
        let init_eq = crate::eq::EqState {
            enabled: settings.eq_enabled,
            preset: settings.eq_preset.clone(),
            bands: settings.eq_bands,
        };
        let audio = AudioEngine::new(api.clone(), rt.handle().clone(), settings.volume, settings.crossfade_secs, init_eq);
        let connect = ConnectReceiver::new(settings.device_id);

        let (ev_tx, ev_rx) = mpsc::channel::<AppEvent>();

        let ctx_repaint = cc.egui_ctx.clone();
        audio.set_repaint_callback(Arc::new(move || {
            ctx_repaint.request_repaint();
        }));

        let tx_toast = ev_tx.clone();
        let ctx_toast = cc.egui_ctx.clone();
        let toast_cb: Arc<dyn Fn(String) + Send + Sync> = Arc::new(move |msg: String| {
            let _ = tx_toast.send(AppEvent::Toast(msg));
            ctx_toast.request_repaint();
        });
        audio.set_toast_callback(toast_cb.clone());

        // Extract native HWND for Windows SMTC
        let hwnd_opt = extract_hwnd(cc);
        let audio_smtc = audio.clone();
        let ctx_smtc = cc.egui_ctx.clone();
        let smtc = Arc::new(std::sync::Mutex::new(SmtcBridge::new(hwnd_opt, move |act| {
            tray::note_smtc_handled();
            match act {
                SmtcAction::Play => audio_smtc.resume(),
                SmtcAction::Pause => {
                    tray::note_media_paused();
                    audio_smtc.pause();
                }
                SmtcAction::Toggle => {
                    if audio_smtc.snapshot().is_playing {
                        tray::note_media_paused();
                    }
                    audio_smtc.toggle_play_pause();
                }
                SmtcAction::Next => audio_smtc.next_track(),
                SmtcAction::Previous => audio_smtc.previous_track(),
                SmtcAction::Stop => audio_smtc.stop(),
                SmtcAction::Seek(pos) => audio_smtc.seek(pos),
            }
            ctx_smtc.request_repaint();
        })));
        let last_smtc_rev = Arc::new(std::sync::atomic::AtomicU64::new(u64::MAX));

        // Keep Windows SMTC synced in the background even while the window is hidden in system tray
        let audio_smtc_sync = audio.clone();
        let smtc_bg = smtc.clone();
        let rev_bg = last_smtc_rev.clone();
        rt.spawn(async move {
            loop {
                audio_smtc_sync.state_notify().notified().await;
                let snap = audio_smtc_sync.snapshot();
                if snap.is_playing {
                    tray::note_audio_playing();
                }
                let prev = rev_bg.swap(snap.state_rev, std::sync::atomic::Ordering::AcqRel);
                if prev != snap.state_rev {
                    let cover_file = audio_smtc_sync.smtc_cover_path();
                    if let Ok(mut bridge) = smtc_bg.lock() {
                        bridge.update_track(snap.current_track.as_ref(), cover_file.as_ref(), snap.duration);
                        if snap.current_track.is_some() {
                            bridge.update_playback(snap.is_playing, snap.position, true);
                        }
                    }
                }
            }
        });

        let tx_tray = ev_tx.clone();
        let ctx_tray = cc.egui_ctx.clone();
        let audio_tray = audio.clone();
        let tray_ctrl = TrayController::new(hwnd_opt, move |act| {
            match act {
                TrayAction::TogglePlayPause => {
                    if audio_tray.snapshot().is_playing {
                        tray::note_media_paused();
                    }
                    audio_tray.toggle_play_pause();
                    ctx_tray.request_repaint();
                }
                TrayAction::NextTrack => {
                    audio_tray.next_track();
                    ctx_tray.request_repaint();
                }
                TrayAction::PrevTrack => {
                    audio_tray.previous_track();
                    ctx_tray.request_repaint();
                }
                TrayAction::MediaFallbackNext => {
                    let snap = audio_tray.snapshot();
                    if snap.current_track.is_some() || !snap.queue.is_empty() {
                        audio_tray.next_track();
                        ctx_tray.request_repaint();
                    }
                }
                TrayAction::MediaFallbackPrev => {
                    let snap = audio_tray.snapshot();
                    if snap.current_track.is_some() || !snap.queue.is_empty() {
                        audio_tray.previous_track();
                        ctx_tray.request_repaint();
                    }
                }
                TrayAction::MediaFallbackStop => {
                    if audio_tray.snapshot().is_playing {
                        audio_tray.stop();
                        ctx_tray.request_repaint();
                    }
                }
                TrayAction::MediaFallbackPlayPause => {
                    let snap = audio_tray.snapshot();
                    if snap.is_playing {
                        tray::note_media_paused();
                        audio_tray.pause();
                        ctx_tray.request_repaint();
                    } else if snap.current_track.is_some() && tray::should_resume_from_media_key() {
                        audio_tray.resume();
                        ctx_tray.request_repaint();
                    }
                }
                TrayAction::Quit => {
                    audio_tray.stop();
                    let _ = tx_tray.send(AppEvent::Tray(TrayAction::Quit));
                    ctx_tray.request_repaint();
                }
                other => {
                    let _ = tx_tray.send(AppEvent::Tray(other));
                    ctx_tray.request_repaint();
                }
            }
        });
        let main_hwnd = hwnd_opt.map(|p| p as isize);
        let init_geom = settings
            .window_width
            .zip(settings.window_height)
            .map(|(w, h)| (w, h, settings.window_x.zip(settings.window_y)));

        let offline_tracks = api.storage.load_offline_manifest();
        let offline_keys = api.storage.offline_key_set(&offline_tracks);
        let offline_bytes = api.storage.total_offline_bytes();
        let cached_home = api.storage.load_home_cache();
        let cached_pls = api.storage.load_playlists_cache().unwrap_or_default();
        let cached_rels = cached_home
            .as_ref()
            .map(|h| h.new_releases.clone())
            .unwrap_or_default();

        let mut liked_map = HashMap::new();
        for t in &offline_tracks {
            liked_map.insert(t.unique_key(), t.liked);
        }
        if let Some(ref h) = cached_home {
            for t in h.recent.iter().chain(h.favorites_preview.iter()) {
                liked_map.insert(t.unique_key(), t.liked);
            }
        }

        let init_server_url = api.api_base();
        let mut app = Self {
            rt,
            api,
            audio,
            connect,
            smtc,
            _tray: tray_ctrl,
            main_hwnd,
            in_tray: false,
            tray_on_close: settings.tray_on_close,
            tray_on_minimize: settings.tray_on_minimize,
            last_saved_geom: init_geom,
            last_known_geom: init_geom,
            geom_save_at: None,
            covers: CoverCache::new(),
            ev_tx,
            ev_rx,
            tab: TabId::Home,
            detail: None,
            detail_gen: 0,
            detail_tracks: Vec::new(),
            detail_release: None,
            detail_artist: None,
            detail_saved_playlist_id: 0,
            detail_loading: false,
            detail_error: None,
            home: cached_home,
            playlists: cached_pls,
            releases: cached_rels,
            selected_wave_mode: "balance".into(),
            online: true,
            home_loading: false,
            home_retry_at: None,
            last_home_err: None,
            batch_like_busy: false,
            batch_like_gen: 0,
            save_playlist_busy: false,
            save_playlist_gen: 0,
            offline_tracks,
            offline_keys,
            offline_bytes,
            downloading_keys: HashSet::new(),
            batch_progress: None,
            liked_map,
            search_query: String::new(),
            last_sent_query: String::new(),
            search_gen: 0,
            search_debounce_at: None,
            search_busy: false,
            search_result: None,
            server_url_input: init_server_url,
            server_checking: false,
            server_ok_name: String::new(),
            server_bot_username: String::new(),
            server_err: None,
            login_code: String::new(),
            login_busy: false,
            login_error: None,
            show_settings: false,
            show_eq: false,
            expanded_player: false,
            artist_picker: None,
            toast: None,
            show_import: false,
            import_tab: ImportTab::LinkOrCode,
            import_url: String::new(),
            import_title: String::new(),
            import_ym_token: String::new(),
            import_ym_likes: true,
            import_text: String::new(),
            import_file_path: String::new(),
            import_busy: false,
            import_err: None,
            sync_busy: false,
            sync_prompt_pl_id: None,
            sync_ym_token: String::new(),
            share_modal: None,
            share_users: Vec::new(),
            share_users_loading: false,
            share_note: String::new(),
            share_filter: String::new(),
            share_code: String::new(),
            share_busy: false,
            show_inbox: false,
            inbox_items: Vec::new(),
            inbox_loading: false,
            inbox_busy: false,
            inbox_accepted: HashSet::new(),
            seeking_pos: None,
            last_smtc_rev,
        };

        if app.api.is_authenticated() {
            app.start_authenticated_services(&cc.egui_ctx);
        } else if !app.server_url_input.is_empty() {
            app.server_checking = true;
            let url = app.server_url_input.clone();
            let api_c = app.api.clone();
            let tx = app.ev_tx.clone();
            let ctx_c = cc.egui_ctx.clone();
            app.rt.spawn(async move {
                let res = api_c.fetch_public_info(&url).await;
                let _ = tx.send(AppEvent::ServerChecked(res));
                ctx_c.request_repaint();
            });
        }

        app
    }

    fn start_authenticated_services(&mut self, ctx: &Context) {
        let tx = self.ev_tx.clone();
        let ctx_t = ctx.clone();
        let toast_cb: Arc<dyn Fn(String) + Send + Sync> = Arc::new(move |msg| {
            let _ = tx.send(AppEvent::Toast(msg));
            ctx_t.request_repaint();
        });
        self.connect
            .start(self.rt.handle(), self.api.clone(), self.audio.clone(), toast_cb);
        self.refresh_home(ctx);
    }

    fn refresh_home(&mut self, ctx: &Context) {
        if self.home_loading {
            return;
        }
        self.home_loading = true;
        self.home_retry_at = None;
        let api = self.api.clone();
        let tx = self.ev_tx.clone();
        let ctx_c = ctx.clone();
        self.rt.spawn(async move {
            let _ = api.fetch_me().await;
            match api.fetch_home().await {
                Ok(h) => {
                    let pls = api.fetch_playlists().await.unwrap_or_else(|_| h.playlists.clone());
                    let rels_empty = h.new_releases.is_empty();
                    let recent_prefetch: Vec<Track> = h.recent.iter().take(2).cloned().collect();
                    let _ = tx.send(AppEvent::HomeLoaded(h, pls));
                    ctx_c.request_repaint();
                    if rels_empty {
                        if let Ok(rels) = api.fetch_releases().await {
                            let _ = tx.send(AppEvent::ReleasesLoaded(rels));
                            ctx_c.request_repaint();
                        }
                    }
                    api.prefetch_tracks(&recent_prefetch).await;
                }
                Err(e) => {
                    let _ = tx.send(AppEvent::HomeErr(e));
                    ctx_c.request_repaint();
                }
            }
        });
    }

    fn show_toast(&mut self, msg: impl Into<String>) {
        self.toast = Some((msg.into(), Instant::now() + Duration::from_secs(2)));
    }

    fn hwnd_ptr(&self) -> Option<*mut std::ffi::c_void> {
        self.main_hwnd.map(|h| h as *mut std::ffi::c_void)
    }

    fn hide_to_tray(&mut self) {
        self.persist_window_geometry_now();
        self.in_tray = true;
        tray::hide_window(self.hwnd_ptr());
    }

    fn restore_from_tray(&mut self) {
        self.in_tray = false;
        tray::restore_window(self.hwnd_ptr());
    }

    fn save_tray_prefs(&self) {
        let mut st = self.api.storage.load_settings();
        st.tray_on_close = self.tray_on_close;
        st.tray_on_minimize = self.tray_on_minimize;
        self.api.storage.save_settings(&st);
    }

    fn persist_window_geometry_now(&mut self) {
        let Some((w, h, pos)) = self.last_known_geom else {
            return;
        };
        if self.last_saved_geom == Some((w, h, pos)) {
            return;
        }
        let mut st = self.api.storage.load_settings();
        st.window_width = Some(w.clamp(620.0, 3400.0));
        st.window_height = Some(h.clamp(440.0, 2100.0));
        if let Some((x, y)) = pos {
            if tray::is_valid_saved_pos(x, y) {
                st.window_x = Some(x);
                st.window_y = Some(y);
            }
        }
        st.tray_on_close = self.tray_on_close;
        st.tray_on_minimize = self.tray_on_minimize;
        self.api.storage.save_settings(&st);
        self.last_saved_geom = Some((w, h, pos));
        self.geom_save_at = None;
    }

    fn track_window_geometry(&mut self, ctx: &Context) {
        let (inner, outer, minimized, maximized) = ctx.input(|i| {
            let vp = i.viewport();
            (
                vp.inner_rect,
                vp.outer_rect,
                vp.minimized.unwrap_or(false),
                vp.maximized.unwrap_or(false),
            )
        });
        if !minimized && !maximized && !self.in_tray && tray::is_window_visible(self.hwnd_ptr()) {
            if let Some(ir) = inner {
                let w = ir.width().round();
                let h = ir.height().round();
                if w >= 600.0 && h >= 420.0 {
                    let pos = outer
                        .map(|o| (o.min.x.round(), o.min.y.round()))
                        .filter(|&(x, y)| tray::is_valid_saved_pos(x, y));
                    let cur = (w, h, pos);
                    let changed = match self.last_known_geom {
                        Some((lw, lh, lpos)) => {
                            (lw - w).abs() >= 2.0 || (lh - h).abs() >= 2.0 || lpos != pos
                        }
                        None => true,
                    };
                    if changed {
                        self.last_known_geom = Some(cur);
                        self.geom_save_at = Some(Instant::now() + Duration::from_millis(550));
                    }
                }
            }
        }
        if let Some(at) = self.geom_save_at {
            if Instant::now() >= at {
                self.persist_window_geometry_now();
            }
        }
    }

    fn sync_likes(&mut self, tracks: &[Track]) {
        for t in tracks {
            self.liked_map.insert(t.unique_key(), t.liked);
        }
    }

    fn is_liked(&self, tr: &Track) -> bool {
        self.liked_map.get(&tr.unique_key()).copied().unwrap_or(tr.liked)
    }

    fn toggle_like(&mut self, tr: Track, ctx: &Context) {
        let key = tr.unique_key();
        let prev = self.is_liked(&tr);
        let next = !prev;
        self.liked_map.insert(key.clone(), next);
        if let Some(ref mut h) = self.home {
            if next {
                h.stats.favorites_count = h.stats.favorites_count.saturating_add(1);
            } else {
                h.stats.favorites_count = h.stats.favorites_count.saturating_sub(1);
            }
        }
        self.show_toast(if next { "Добавлено в Любимые" } else { "Убрано из Любимых" });
        let api = self.api.clone();
        let tx = self.ev_tx.clone();
        let ctx_c = ctx.clone();
        self.rt.spawn(async move {
            if let Err(e) = api.toggle_like(&tr, next).await {
                let _ = tx.send(AppEvent::LikeReverted(key, prev, e));
            }
            ctx_c.request_repaint();
        });
    }

    fn like_all_detail(&mut self, view: &DetailView, tracks: &[Track], ctx: &Context) {
        if self.batch_like_busy || tracks.is_empty() {
            return;
        }
        self.batch_like_busy = true;
        self.batch_like_gen = self.batch_like_gen.wrapping_add(1);
        let gen = self.batch_like_gen;
        let keys: Vec<String> = tracks.iter().map(|t| t.unique_key()).collect();
        let playlist_id = match view {
            DetailView::Playlist(pl) if pl.source != "favorites" => Some(pl.id),
            _ => None,
        };
        let tracks_owned = if playlist_id.is_some() { Vec::new() } else { tracks.to_vec() };
        let api = self.api.clone();
        let tx = self.ev_tx.clone();
        let ctx_c = ctx.clone();
        self.show_toast("Добавляю все треки в Любимые...");
        self.rt.spawn(async move {
            let res = if let Some(pid) = playlist_id {
                api.like_all_playlist(pid).await
            } else {
                api.like_tracks_batch(&tracks_owned).await
            };
            let _ = tx.send(AppEvent::BatchLikeDone(gen, keys, res));
            ctx_c.request_repaint();
        });
    }

    fn toggle_save_detail_playlist(&mut self, view: &DetailView, tracks: &[Track], ctx: &Context) {
        if self.save_playlist_busy || tracks.is_empty() {
            return;
        }
        let (album_id, title) = match view {
            DetailView::Release(rel) => {
                let art = self.detail_release.as_ref().map(|r| r.artist.clone()).unwrap_or_else(|| rel.artist.clone());
                let ttl = self.detail_release.as_ref().map(|r| r.title.clone()).unwrap_or_else(|| rel.title.clone());
                let aid = self.detail_release.as_ref().map(|r| r.album_id.clone()).filter(|s| !s.is_empty()).unwrap_or_else(|| rel.album_id.clone());
                let full = if art.is_empty() { ttl } else { format!("{art} — {ttl}") };
                (Some(aid), full)
            }
            DetailView::TrackAlbum(tr) => {
                let art = self.detail_release.as_ref().map(|r| r.artist.clone()).unwrap_or_else(|| tr.artist.clone());
                let ttl = self.detail_release.as_ref().map(|r| r.title.clone()).unwrap_or_else(|| tr.album.clone());
                let aid = self.detail_release.as_ref().map(|r| r.album_id.clone()).filter(|s| !s.is_empty());
                let full = if art.is_empty() { ttl } else { format!("{art} — {ttl}") };
                (aid, full)
            }
            _ => return,
        };
        self.save_playlist_busy = true;
        self.save_playlist_gen = self.save_playlist_gen.wrapping_add(1);
        let gen = self.save_playlist_gen;
        let mode = if self.detail_saved_playlist_id > 0 { "remove" } else { "save" };
        let tracks_owned = tracks.to_vec();
        let api = self.api.clone();
        let tx = self.ev_tx.clone();
        let ctx_c = ctx.clone();
        self.rt.spawn(async move {
            let res = api
                .save_playlist_to_library(album_id.as_deref(), &title, "deezer_release", &tracks_owned, mode)
                .await;
            let _ = tx.send(AppEvent::SavePlaylistDone(gen, res));
            ctx_c.request_repaint();
        });
    }

    fn try_play_track(&mut self, tr: &Track, queue_ctx: &[Track], wm: Option<String>) {
        if !self.online && !self.offline_keys.contains(&tr.unique_key()) {
            self.show_toast("Трек не скачан для офлайн-режима");
            return;
        }
        if !self.online {
            let dl: Vec<Track> = queue_ctx
                .iter()
                .filter(|t| self.offline_keys.contains(&t.unique_key()))
                .cloned()
                .collect();
            self.audio.play(tr.clone(), Some(if dl.is_empty() { vec![tr.clone()] } else { dl }), wm);
        } else {
            self.audio.play(tr.clone(), Some(queue_ctx.to_vec()), wm);
        }
    }

    fn dislike_and_skip(&mut self, tr: Track) {
        self.liked_map.insert(tr.unique_key(), false);
        self.show_toast("Пропускаю — учту для Волны");
        let api = self.api.clone();
        self.rt.spawn(async move {
            let _ = api.send_dislike(&tr).await;
        });
        self.audio.next_track();
    }

    fn queue_play_next(&mut self, tr: Track) {
        if !self.online && !self.offline_keys.contains(&tr.unique_key()) {
            self.show_toast("Трек не скачан для офлайн-режима");
            return;
        }
        if self.audio.play_next(tr.clone()) {
            self.show_toast(format!("Следующим: {} — {}", tr.artist, tr.title));
        } else {
            self.show_toast("Этот трек уже играет");
        }
    }

    fn download_track(&mut self, tr: Track, ctx: &Context) {
        let key = tr.unique_key();
        if self.offline_keys.contains(&key) || self.downloading_keys.contains(&key) {
            return;
        }
        self.downloading_keys.insert(key.clone());
        let api = self.api.clone();
        let tx = self.ev_tx.clone();
        let ctx_c = ctx.clone();
        self.rt.spawn(async move {
            match api.fetch_audio_bytes_opts(&tr, true).await {
                Ok((bytes, ext)) => {
                    let cov = api.fetch_cover_bytes(&tr.cover_proxy_path).await;
                    let ok = api
                        .storage
                        .save_offline_track(&tr, &bytes, &ext, cov.as_deref())
                        .is_ok();
                    let list = api.storage.load_offline_manifest();
                    let total = api.storage.total_offline_bytes();
                    let _ = tx.send(AppEvent::DownloadDone(key, list, total, ok));
                }
                Err(_) => {
                    let list = api.storage.load_offline_manifest();
                    let total = api.storage.total_offline_bytes();
                    let _ = tx.send(AppEvent::DownloadDone(key, list, total, false));
                }
            }
            ctx_c.request_repaint();
        });
    }

    fn download_batch(&mut self, title: String, tracks: Vec<Track>, ctx: &Context) {
        if self.batch_progress.is_some() {
            return;
        }
        let pending: Vec<Track> = tracks
            .into_iter()
            .filter(|t| !self.offline_keys.contains(&t.unique_key()))
            .collect();
        if pending.is_empty() {
            self.show_toast("Все треки уже скачаны");
            return;
        }
        let total_n = pending.len();
        self.batch_progress = Some((title.clone(), 0, total_n));
        let api = self.api.clone();
        let tx = self.ev_tx.clone();
        let ctx_c = ctx.clone();
        self.rt.spawn(async move {
            let mut done = 0usize;
            let mut failed = 0usize;
            for tr in pending {
                if let Ok((bytes, ext)) = api.fetch_audio_bytes_opts(&tr, false).await {
                    let cov = api.fetch_cover_bytes(&tr.cover_proxy_path).await;
                    if api
                        .storage
                        .save_offline_track(&tr, &bytes, &ext, cov.as_deref())
                        .is_ok()
                    {
                        done += 1;
                    } else {
                        failed += 1;
                    }
                } else {
                    failed += 1;
                }
                let list = api.storage.load_offline_manifest();
                let sz = api.storage.total_offline_bytes();
                let _ = tx.send(AppEvent::OfflineUpdated(list, sz));
                let _ = tx.send(AppEvent::BatchProgress(Some((title.clone(), done, total_n))));
                ctx_c.request_repaint();
            }
            let _ = tx.send(AppEvent::BatchProgress(None));
            let msg = if failed == 0 {
                format!("Скачано треков: {done}")
            } else {
                format!("Скачано: {done}, не удалось: {failed}")
            };
            let _ = tx.send(AppEvent::Toast(msg));
            ctx_c.request_repaint();
        });
    }

    fn open_detail(&mut self, view: DetailView, ctx: &Context) {
        self.expanded_player = false;
        self.detail_gen = self.detail_gen.wrapping_add(1);
        let gen = self.detail_gen;
        self.detail = Some(view.clone());
        self.detail_tracks.clear();
        self.detail_release = None;
        self.detail_artist = None;
        self.detail_saved_playlist_id = 0;
        self.detail_error = None;
        self.detail_loading = true;

        // Instant local/offline pre-fill for Favorites & Playlists
        let local_fallback: Vec<Track> = match &view {
            DetailView::Favorites => self
                .api
                .storage
                .load_playlist_tracks_cache(0, true)
                .filter(|v| !v.is_empty())
                .unwrap_or_else(|| self.offline_tracks.clone()),
            DetailView::Playlist(pl) => self
                .api
                .storage
                .load_playlist_tracks_cache(pl.id, pl.source == "favorites")
                .unwrap_or_default(),
            _ => Vec::new(),
        };
        if !local_fallback.is_empty() {
            self.sync_likes(&local_fallback);
            self.detail_tracks = local_fallback.clone();
            self.detail_loading = false;
        }

        let api = self.api.clone();
        let tx = self.ev_tx.clone();
        let ctx_c = ctx.clone();
        self.rt.spawn(async move {
            match view {
                DetailView::Favorites => match api.fetch_all_favorites().await {
                    Ok(trs) => {
                        let _ = tx.send(AppEvent::DetailTracksLoaded(gen, trs, None, None));
                    }
                    Err(e) => {
                        if local_fallback.is_empty() {
                            let _ = tx.send(AppEvent::DetailErr(gen, e));
                        }
                    }
                },
                DetailView::Playlist(pl) => match api.fetch_all_playlist_tracks(pl.id).await {
                    Ok((_, trs)) => {
                        let _ = tx.send(AppEvent::DetailTracksLoaded(gen, trs, None, None));
                    }
                    Err(e) => {
                        if local_fallback.is_empty() {
                            let _ = tx.send(AppEvent::DetailErr(gen, e));
                        }
                    }
                },
                DetailView::Release(rel) => match api.fetch_release_detail(&rel.album_id).await {
                    Ok(rd) => {
                        let trs = rd.tracks.clone();
                        let _ = tx.send(AppEvent::DetailTracksLoaded(gen, trs, Some(rd), None));
                    }
                    Err(e) => {
                        let _ = tx.send(AppEvent::DetailErr(gen, e));
                    }
                },
                DetailView::TrackAlbum(tr) => match api.fetch_track_album(&tr).await {
                    Ok(rd) => {
                        let trs = rd.tracks.clone();
                        let _ = tx.send(AppEvent::DetailTracksLoaded(gen, trs, Some(rd), None));
                    }
                    Err(e) => {
                        let _ = tx.send(AppEvent::DetailErr(gen, e));
                    }
                },
                DetailView::Artist(art) => match api.fetch_artist_detail(&art.artist_id, &art.name).await {
                    Ok(ad) => {
                        let trs = ad.tracks.clone();
                        let _ = tx.send(AppEvent::DetailTracksLoaded(gen, trs, None, Some(ad)));
                    }
                    Err(e) => {
                        let _ = tx.send(AppEvent::DetailErr(gen, e));
                    }
                },
            }
            ctx_c.request_repaint();
        });
    }

    fn open_artist_from(&mut self, artist: &str, title: &str, ctx: &Context) {
        let parsed = parse_track_artists(artist, title);
        if parsed.len() > 1 {
            self.artist_picker = Some(parsed);
        } else if let Some(name) = parsed.into_iter().next() {
            self.open_detail(
                DetailView::Artist(ArtistItem {
                    artist_id: "0".into(),
                    name,
                    ..Default::default()
                }),
                ctx,
            );
        }
    }

    fn process_events(&mut self, ctx: &Context) {
        while let Ok(ev) = self.ev_rx.try_recv() {
            match ev {
                AppEvent::ServerChecked(res) => {
                    self.server_checking = false;
                    match res {
                        Ok((saved_url, info)) => {
                            self.server_url_input = saved_url;
                            self.server_ok_name = if info.app_name.is_empty() {
                                "FreeWave".into()
                            } else {
                                info.app_name
                            };
                            self.server_bot_username = info.bot_username.trim_start_matches('@').to_string();
                            self.server_err = None;
                        }
                        Err(e) => {
                            self.server_ok_name.clear();
                            self.server_bot_username.clear();
                            self.server_err = Some(e);
                        }
                    }
                }
                AppEvent::LoginOk(_) => {
                    self.login_busy = false;
                    self.login_error = None;
                    self.login_code.clear();
                    self.start_authenticated_services(ctx);
                }
                AppEvent::LoginErr(e) => {
                    self.login_busy = false;
                    self.login_error = Some(e);
                }
                AppEvent::HomeLoaded(h, pls) => {
                    self.online = true;
                    self.home_loading = false;
                    self.home_retry_at = None;
                    self.last_home_err = None;
                    self.sync_likes(&h.recent);
                    self.sync_likes(&h.favorites_preview);
                    if !h.new_releases.is_empty() {
                        self.releases = h.new_releases.clone();
                    }
                    self.playlists = pls;
                    self.home = Some(h);
                }
                AppEvent::HomeErr(err) => {
                    if !self.connect.is_online() {
                        self.online = false;
                    }
                    self.home_loading = false;
                    self.last_home_err = Some(err);
                    self.home_retry_at = Some(Instant::now() + Duration::from_secs(6));
                }
                AppEvent::ReleasesLoaded(rels) => {
                    self.releases = rels;
                }
                AppEvent::DetailTracksLoaded(gen, trs, rel, art) => {
                    if gen == self.detail_gen {
                        self.sync_likes(&trs);
                        self.detail_tracks = trs;
                        self.detail_saved_playlist_id = rel.as_ref().map(|r| r.saved_playlist_id).unwrap_or(0);
                        self.detail_release = rel;
                        self.detail_artist = art;
                        self.detail_loading = false;
                        self.detail_error = None;
                    }
                }
                AppEvent::DetailErr(gen, err) => {
                    if gen == self.detail_gen {
                        self.detail_loading = false;
                        self.detail_error = Some(err);
                    }
                }
                AppEvent::SearchLoaded(gen, payload) => {
                    if gen == self.search_gen {
                        self.sync_likes(&payload.tracks);
                        self.search_result = Some(payload);
                        self.search_busy = false;
                    }
                }
                AppEvent::SearchErr(gen, err) => {
                    if gen == self.search_gen {
                        self.search_busy = false;
                        self.show_toast(format!("Ошибка поиска: {err}"));
                    }
                }
                AppEvent::LikeReverted(key, prev, err) => {
                    self.liked_map.insert(key, prev);
                    if let Some(ref mut h) = self.home {
                        if prev {
                            h.stats.favorites_count = h.stats.favorites_count.saturating_add(1);
                        } else {
                            h.stats.favorites_count = h.stats.favorites_count.saturating_sub(1);
                        }
                    }
                    self.show_toast(format!("Не удалось сохранить лайк: {err}"));
                }
                AppEvent::BatchLikeDone(gen, keys, res) => {
                    if gen == self.batch_like_gen {
                        self.batch_like_busy = false;
                    }
                    match res {
                        Ok(r) => {
                            for k in keys {
                                self.liked_map.insert(k, true);
                            }
                            if let Some(ref mut h) = self.home {
                                h.stats.favorites_count = r.favorites_count;
                            }
                            if r.added > 0 {
                                self.show_toast(format!("Добавлено в Любимые: +{}", r.added));
                            } else {
                                self.show_toast("Все треки уже в Любимых");
                            }
                        }
                        Err(e) => {
                            self.show_toast(format!("Не удалось добавить: {e}"));
                        }
                    }
                }
                AppEvent::SavePlaylistDone(gen, res) => {
                    if gen == self.save_playlist_gen {
                        self.save_playlist_busy = false;
                    }
                    match res {
                        Ok(r) => {
                            self.detail_saved_playlist_id = if r.saved { r.playlist_id } else { 0 };
                            if r.saved {
                                if let Some(pl) = r.playlist {
                                    self.playlists.retain(|p| p.id != pl.id);
                                    self.playlists.push(pl);
                                    self.api.storage.save_playlists_cache(&self.playlists);
                                }
                                self.show_toast("Альбом добавлен в медиатеку");
                            } else {
                                if r.removed_id > 0 {
                                    self.playlists.retain(|p| p.id != r.removed_id);
                                    self.api.storage.save_playlists_cache(&self.playlists);
                                }
                                self.show_toast("Альбом убран из медиатеки");
                            }
                        }
                        Err(e) => {
                            self.show_toast(format!("Не удалось сохранить альбом: {e}"));
                        }
                    }
                }
                AppEvent::ImportPlaylistDone(res) => {
                    self.import_busy = false;
                    match res {
                        Ok(r) if r.ok => {
                            self.import_err = None;
                            self.import_ym_token.clear();
                            self.show_import = false;
                            let msg = format!("Импортировано треков: {}", r.imported_count);
                            self.show_toast(msg);
                            self.refresh_home(ctx);
                        }
                        Ok(r) => {
                            self.import_err = Some(r.error.unwrap_or_else(|| "Не удалось импортировать плейлист".into()));
                        }
                        Err(e) => {
                            self.import_err = Some(e);
                        }
                    }
                }
                AppEvent::SyncPlaylistDone(pid, res) => {
                    self.sync_busy = false;
                    match res {
                        Ok(r) if r.ok => {
                            self.sync_ym_token.clear();
                            self.sync_prompt_pl_id = None;
                            let msg = if r.added > 0 {
                                format!("Синхронизировано: +{} треков", r.added)
                            } else {
                                "Плейлист уже актуален".into()
                            };
                            self.show_toast(msg);
                            let updated_pl = r.playlist;
                            if let Some(ref pl_upd) = updated_pl {
                                if let Some(slot) = self.playlists.iter_mut().find(|p| p.id == pl_upd.id) {
                                    *slot = pl_upd.clone();
                                    self.api.storage.save_playlists_cache(&self.playlists);
                                }
                            }
                            if let Some(DetailView::Playlist(pl)) = self.detail.clone() {
                                if pl.id == pid {
                                    let next_pl = updated_pl.unwrap_or(pl);
                                    self.detail = Some(DetailView::Playlist(next_pl.clone()));
                                    self.open_detail(DetailView::Playlist(next_pl), ctx);
                                }
                            }
                            self.refresh_home(ctx);
                        }
                        Ok(r) => {
                            let msg = r.error.unwrap_or_else(|| "Не удалось обновить".into());
                            if msg.contains("OAuth") || msg.contains("токен") {
                                self.sync_prompt_pl_id = Some(pid);
                            } else {
                                self.show_toast(msg);
                            }
                        }
                        Err(e) => {
                            if e.contains("OAuth") || e.contains("токен") {
                                self.sync_prompt_pl_id = Some(pid);
                            } else {
                                self.show_toast(e);
                            }
                        }
                    }
                }
                AppEvent::ShareUsersLoaded(res) => {
                    self.share_users_loading = false;
                    match res {
                        Ok(list) => self.share_users = list,
                        Err(e) => self.show_toast(e),
                    }
                }
                AppEvent::ShareCodeLoaded(pid, code) => {
                    if let Some(ShareModalTarget::Playlist(pl)) = &self.share_modal {
                        if pl.id == pid {
                            self.share_code = code;
                        }
                    }
                }
                AppEvent::ShareSent(res) => {
                    self.share_busy = false;
                    match res {
                        Ok(who) => {
                            self.share_modal = None;
                            self.share_note.clear();
                            self.show_toast(format!("Отправлено: {who}"));
                        }
                        Err(e) => self.show_toast(format!("Ошибка отправки: {e}")),
                    }
                }
                AppEvent::InboxLoaded(res) => {
                    self.inbox_loading = false;
                    match res {
                        Ok(r) => {
                            self.inbox_items = r.items;
                            if let Some(ref mut h) = self.home {
                                h.stats.inbox_unseen = 0;
                            }
                        }
                        Err(e) => self.show_toast(e),
                    }
                }
                AppEvent::InboxActionDone(res) => {
                    self.inbox_busy = false;
                    match res {
                        Ok((msg, refresh, accepted_id)) => {
                            if let Some(aid) = accepted_id {
                                self.inbox_accepted.insert(aid);
                            }
                            self.show_toast(msg);
                            if refresh {
                                self.refresh_home(ctx);
                            }
                            self.load_inbox(ctx);
                        }
                        Err(e) => self.show_toast(e),
                    }
                }
                AppEvent::OfflineUpdated(list, bytes) => {
                    self.sync_likes(&list);
                    self.offline_keys = self.api.storage.offline_key_set(&list);
                    self.offline_tracks = list;
                    self.offline_bytes = bytes;
                }
                AppEvent::DownloadDone(key, list, bytes, ok) => {
                    self.downloading_keys.remove(&key);
                    self.sync_likes(&list);
                    self.offline_keys = self.api.storage.offline_key_set(&list);
                    self.offline_tracks = list;
                    self.offline_bytes = bytes;
                    self.show_toast(if ok { "Скачано на компьютер" } else { "Не удалось скачать трек" });
                }
                AppEvent::BatchProgress(bp) => {
                    self.batch_progress = bp;
                }
                AppEvent::Toast(msg) => {
                    self.show_toast(msg);
                }
                AppEvent::Tray(act) => match act {
                    TrayAction::Show => {
                        self.in_tray = false;
                        self.restore_from_tray();
                    }
                    TrayAction::Quit => {
                        tray::request_quit();
                        self.persist_window_geometry_now();
                        ctx.send_viewport_cmd(egui::ViewportCommand::Close);
                    }
                    _ => {}
                },
            }
        }

        // Expire toast
        if let Some((_, exp)) = &self.toast {
            if Instant::now() >= *exp {
                self.toast = None;
            }
        }

        // Search debounce (320 ms)
        if let Some(at) = self.search_debounce_at {
            if Instant::now() >= at {
                self.search_debounce_at = None;
                let q = self.search_query.trim().to_string();
                if !q.is_empty() && q != self.last_sent_query {
                    self.last_sent_query = q.clone();
                    self.search_gen = self.search_gen.wrapping_add(1);
                    let gen = self.search_gen;
                    self.search_busy = true;
                    let api = self.api.clone();
                    let tx = self.ev_tx.clone();
                    let ctx_c = ctx.clone();
                    self.rt.spawn(async move {
                        match api.search(&q).await {
                            Ok(res) => {
                                let _ = tx.send(AppEvent::SearchLoaded(gen, res));
                            }
                            Err(e) => {
                                let _ = tx.send(AppEvent::SearchErr(gen, e));
                            }
                        }
                        ctx_c.request_repaint();
                    });
                }
            } else {
                ctx.request_repaint_after(at.saturating_duration_since(Instant::now()));
            }
        }

        // Auto-recover from Offline mode as soon as Connect is online or retry timer fires
        if self.api.is_authenticated() && !self.online && !self.home_loading {
            let timer_due = self.home_retry_at.is_some_and(|at| Instant::now() >= at);
            if self.connect.is_online() || timer_due {
                self.refresh_home(ctx);
            }
        }
    }

    fn sync_smtc(&mut self, snap: &PlayerSnapshot) {
        if snap.is_playing {
            tray::note_audio_playing();
        }
        let prev = self
            .last_smtc_rev
            .swap(snap.state_rev, std::sync::atomic::Ordering::AcqRel);
        if prev == snap.state_rev {
            return;
        }
        let cover_file = self.audio.smtc_cover_path();
        if let Ok(mut bridge) = self.smtc.lock() {
            bridge.update_track(snap.current_track.as_ref(), cover_file.as_ref(), snap.duration);
            if snap.current_track.is_some() {
                bridge.update_playback(snap.is_playing, snap.position, true);
            }
        }
    }

    fn draw_cover(&mut self, ui: &mut egui::Ui, ctx: &Context, key: &str, proxy: &str, off_key: Option<&str>, size: f32, radius: f32) {
        let (rect, _) = ui.allocate_exact_size(Vec2::splat(size), Sense::hover());
        if !ui.is_rect_visible(rect.expand(180.0)) {
            return;
        }
        let tex = self
            .covers
            .get_or_load(ctx, self.rt.handle(), &self.api, key, proxy, off_key);
        if let Some(tid) = tex {
            ui.painter().image(
                tid,
                rect,
                egui::Rect::from_min_max(egui::pos2(0.0, 0.0), egui::pos2(1.0, 1.0)),
                Color32::WHITE,
            );
            // Subtle rounded frame overlay to soften corners cleanly
            ui.painter().rect_stroke(rect, Rounding::same(radius), Stroke::new(1.0_f32, Color32::from_rgba_premultiplied(255, 255, 255, 22)));
        } else {
            ui.painter().rect_filled(rect, Rounding::same(radius), Color32::from_rgb(30, 33, 50));
            ui.painter().text(
                rect.center(),
                egui::Align2::CENTER_CENTER,
                "♪",
                FontId::proportional((size * 0.42).clamp(14.0, 40.0)),
                Color32::from_rgb(130, 136, 165),
            );
        }
    }

    fn draw_track_row(&mut self, ui: &mut egui::Ui, ctx: &Context, tr: &Track, queue_ctx: &[Track], snap: &PlayerSnapshot, allow_delete_offline: bool, keep_wave_on_click: bool) {
        let key = tr.unique_key();
        let is_current = snap.current_track.as_ref().map(|c| c.unique_key()) == Some(key.clone());
        let is_liked = self.is_liked(tr);
        let is_off = self.offline_keys.contains(&key);
        let is_dl = self.downloading_keys.contains(&key);

        let bg = if is_current {
            Color32::from_rgba_premultiplied(255, 107, 54, 24)
        } else {
            Color32::TRANSPARENT
        };

        let frame = Frame::none()
            .fill(bg)
            .rounding(Rounding::same(10.0))
            .inner_margin(Margin::symmetric(10.0, 6.0));

        let resp = frame.show(ui, |ui| {
            let row_inner_w = ui.available_width().max(260.0);
            ui.allocate_ui_with_layout(Vec2::new(row_inner_w, 42.0), Layout::left_to_right(Align::Center), |ui| {
                self.draw_cover(
                    ui,
                    ctx,
                    &key,
                    &tr.cover_proxy_path,
                    if is_off { Some(key.as_str()) } else { None },
                    42.0,
                    8.0,
                );
                ui.add_space(6.0);

                // Title & artist clickable area
                let text_w = (ui.available_width() - 238.0).max(90.0);
                ui.allocate_ui_with_layout(Vec2::new(text_w, 42.0), Layout::top_down(Align::Min), |ui| {
                    let title_col = if is_current { BRAND_CORAL } else { TEXT_PRIMARY };
                    let title_resp = ui.add(
                        egui::Label::new(
                            RichText::new(&tr.title).size(14.0).strong().color(title_col),
                        )
                        .truncate()
                        .sense(Sense::click()),
                    );
                    if title_resp.clicked() {
                        let wm = if keep_wave_on_click { snap.active_wave_mode.clone() } else { None };
                        self.try_play_track(tr, queue_ctx, wm);
                    }
                    if title_resp.hovered() {
                        ui.ctx().set_cursor_icon(CursorIcon::PointingHand);
                    }

                    let art_resp = ui.add(
                        egui::Label::new(
                            RichText::new(&tr.artist).size(12.0).color(TEXT_SECONDARY),
                        )
                        .truncate()
                        .sense(Sense::click()),
                    );
                    if art_resp.clicked() {
                        self.open_artist_from(&tr.artist, &tr.title, ctx);
                    }
                    if art_resp.hovered() {
                        ui.ctx().set_cursor_icon(CursorIcon::PointingHand);
                    }
                });

                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                    ui.label(
                        RichText::new(format_duration(tr.duration_s as f64))
                            .size(11.5)
                            .color(TEXT_SECONDARY),
                    );
                    ui.add_space(6.0);

                    if allow_delete_offline {
                        if ui.small_button(RichText::new("✕").color(TEXT_SECONDARY)).on_hover_text("Удалить из офлайна").clicked() {
                            let list = self.api.storage.remove_offline_track(&key);
                            let sz = self.api.storage.total_offline_bytes();
                            self.offline_keys = self.api.storage.offline_key_set(&list);
                            self.offline_tracks = list;
                            self.offline_bytes = sz;
                            self.show_toast("Удалено из офлайна");
                        }
                    } else if is_off {
                        ui.label(RichText::new("✓").size(13.0).color(BRAND_MINT))
                            .on_hover_text("Скачано на ПК");
                    } else if is_dl {
                        ui.spinner();
                    } else if ui
                        .add(egui::Button::new(RichText::new("↓").size(14.0).color(TEXT_SECONDARY)).frame(false))
                        .on_hover_text("Скачать в офлайн")
                        .clicked()
                    {
                        self.download_track(tr.clone(), ctx);
                    }

                    ui.add_space(4.0);
                    if ui
                        .add(egui::Button::new(RichText::new("✉").size(13.5).color(TEXT_SECONDARY)).frame(false))
                        .on_hover_text("Поделиться треком с другом")
                        .clicked()
                    {
                        self.open_share_modal(ShareModalTarget::Track(tr.clone()), ctx);
                    }

                    if !is_current {
                        ui.add_space(4.0);
                        if ui
                            .add(egui::Button::new(RichText::new("⏭").size(14.5).color(TEXT_SECONDARY)).frame(false))
                            .on_hover_text("Играть далее (следующим в очереди)")
                            .clicked()
                        {
                            self.queue_play_next(tr.clone());
                        }
                    }

                    ui.add_space(4.0);
                    if ui
                        .add(egui::Button::new(RichText::new("≈").size(15.5).strong().color(BRAND_MINT)).frame(false))
                        .on_hover_text("Запустить волну по этому треку")
                        .clicked()
                    {
                        self.audio.start_wave(
                            "seed".into(),
                            tr.artist.clone(),
                            tr.title.clone(),
                            Some(format!("Волна: {} — {}", tr.artist, tr.title)),
                        );
                    }

                    ui.add_space(4.0);
                    let heart_col = if is_liked { HEART_RED } else { TEXT_SECONDARY };
                    let heart_sym = if is_liked { "♥" } else { "♡" };
                    if ui
                        .add(egui::Button::new(RichText::new(heart_sym).size(16.0).color(heart_col)).frame(false))
                        .on_hover_text(if is_liked { "Убрать из Любимых" } else { "В Любимые" })
                        .clicked()
                    {
                        self.toggle_like(tr.clone(), ctx);
                    }

                    ui.add_space(4.0);
                    let play_sym = if is_current && snap.is_playing { "⏸" } else { "▶" };
                    if ui
                        .add(egui::Button::new(RichText::new(play_sym).size(13.0).color(if is_current { BRAND_CORAL } else { TEXT_PRIMARY })).frame(false))
                        .clicked()
                    {
                        if is_current {
                            self.audio.toggle_play_pause();
                        } else {
                            let wm = if keep_wave_on_click { snap.active_wave_mode.clone() } else { None };
                            self.try_play_track(tr, queue_ctx, wm);
                        }
                    }
                });
            });
        });

        if resp.response.hovered() {
            ui.painter().rect_stroke(
                resp.response.rect,
                Rounding::same(10.0),
                Stroke::new(1.0_f32, Color32::from_rgba_premultiplied(255, 255, 255, 18)),
            );
        }
        resp.response.context_menu(|ui| {
            if !is_current {
                if ui.button("⏭ Играть далее").clicked() {
                    self.queue_play_next(tr.clone());
                    ui.close_menu();
                }
            }
            if ui.button("≈ Волна по треку").clicked() {
                self.audio.start_wave(
                    "seed".into(),
                    tr.artist.clone(),
                    tr.title.clone(),
                    Some(format!("Волна: {} — {}", tr.artist, tr.title)),
                );
                ui.close_menu();
            }
            let like_label = if is_liked { "♥ Убрать из Любимых" } else { "♡ В Любимые" };
            if ui.button(like_label).clicked() {
                self.toggle_like(tr.clone(), ctx);
                ui.close_menu();
            }
            if !is_off && !is_dl && self.online {
                if ui.button("⬇ Скачать офлайн").clicked() {
                    self.download_track(tr.clone(), ctx);
                    ui.close_menu();
                }
            }
            if ui.button("✉ Поделиться с другом").clicked() {
                self.open_share_modal(ShareModalTarget::Track(tr.clone()), ctx);
                ui.close_menu();
            }
        });
    }

    fn draw_virtual_track_list(
        &mut self,
        ui: &mut egui::Ui,
        ctx: &Context,
        tracks: &[Track],
        snap: &PlayerSnapshot,
        allow_delete_offline: bool,
        keep_wave_on_click: bool,
    ) {
        const ROW_H: f32 = 54.0;
        const ROW_GAP: f32 = 4.0;
        const ROW_STEP: f32 = ROW_H + ROW_GAP;

        Frame::none()
            .fill(BG_CARD)
            .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
            .rounding(Rounding::same(16.0))
            .inner_margin(Margin::same(10.0))
            .show(ui, |ui| {
                let avail_w = ui.available_width().max(260.0);
                ui.set_width(avail_w);
                ui.spacing_mut().item_spacing.y = 0.0;

                let total = tracks.len();
                if total == 0 {
                    return;
                }

                let top_y = ui.cursor().top();
                let clip = ui.clip_rect().expand(240.0);
                let first_idx = (((clip.min.y - top_y) / ROW_STEP).floor().max(0.0) as usize).min(total);
                let last_idx = (((clip.max.y - top_y) / ROW_STEP).ceil().max(0.0) as usize).min(total);

                if first_idx > 0 {
                    let top_h = if first_idx == total {
                        (total as f32 * ROW_STEP - ROW_GAP).max(0.0)
                    } else {
                        first_idx as f32 * ROW_STEP
                    };
                    ui.allocate_exact_size(Vec2::new(avail_w, top_h), Sense::hover());
                }

                for (offset, tr) in tracks[first_idx..last_idx].iter().enumerate() {
                    let abs_idx = first_idx + offset;
                    ui.push_id(abs_idx, |ui| {
                        self.draw_track_row(ui, ctx, tr, tracks, snap, allow_delete_offline, keep_wave_on_click);
                    });
                    if abs_idx + 1 < total {
                        ui.add_space(ROW_GAP);
                    }
                }

                if last_idx < total {
                    let rem = total - last_idx;
                    let tail_h = (rem as f32 * ROW_STEP - ROW_GAP).max(0.0);
                    if tail_h > 0.0 {
                        ui.allocate_exact_size(Vec2::new(avail_w, tail_h), Sense::hover());
                    }
                }
            });
    }

    fn draw_login(&mut self, ctx: &Context) {
        egui::CentralPanel::default()
            .frame(Frame::none().fill(BG_BASE))
            .show(ctx, |ui| {
                ui.vertical_centered(|ui| {
                    ui.add_space(64.0);
                    Frame::none()
                        .fill(BG_CARD)
                        .rounding(Rounding::same(22.0))
                        .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                        .inner_margin(Margin::same(30.0))
                        .show(ui, |ui| {
                            ui.set_width(410.0);
                            ui.vertical_centered(|ui| {
                                ui.label(RichText::new("FreeWave").size(28.0).strong().color(TEXT_PRIMARY));
                                ui.add_space(6.0);
                                ui.label(
                                    RichText::new("Нативный Rust-плеер • 0% браузерного мусора")
                                        .size(12.5)
                                        .color(BRAND_MINT),
                                );
                                ui.add_space(18.0);
                                ui.label(RichText::new("Адрес твоего сервера FreeWave:").size(12.5).color(TEXT_SECONDARY));
                                ui.add_space(6.0);
                                ui.horizontal(|ui| {
                                    let srv_edit = ui.add_sized(
                                        [278.0, 34.0],
                                        TextEdit::singleline(&mut self.server_url_input)
                                            .hint_text("https://music.example.com"),
                                    );
                                    let srv_enter = srv_edit.lost_focus() && ui.input(|i| i.key_pressed(egui::Key::Enter));
                                    let srv_click = ui
                                        .add_enabled(
                                            !self.server_checking && !self.server_url_input.trim().is_empty(),
                                            egui::Button::new(
                                                RichText::new(if self.server_checking { "..." } else { "Подключить" })
                                                    .size(12.5)
                                                    .strong(),
                                            )
                                            .min_size(Vec2::new(118.0, 34.0))
                                            .fill(BRAND_VIOLET)
                                            .rounding(Rounding::same(10.0)),
                                        )
                                        .clicked();
                                    if (srv_click || srv_enter)
                                        && !self.server_checking
                                        && !self.server_url_input.trim().is_empty()
                                    {
                                        self.server_checking = true;
                                        self.server_err = None;
                                        let url = self.server_url_input.trim().to_string();
                                        let api_c = self.api.clone();
                                        let tx = self.ev_tx.clone();
                                        let ctx_c = ctx.clone();
                                        self.rt.spawn(async move {
                                            let res = api_c.fetch_public_info(&url).await;
                                            let _ = tx.send(AppEvent::ServerChecked(res));
                                            ctx_c.request_repaint();
                                        });
                                    }
                                });
                                if !self.server_ok_name.is_empty() && self.server_err.is_none() {
                                    ui.add_space(4.0);
                                    let badge = if self.server_bot_username.is_empty() {
                                        format!("Подключено: {}", self.server_ok_name)
                                    } else {
                                        format!("Подключено: {} (@{})", self.server_ok_name, self.server_bot_username)
                                    };
                                    ui.label(RichText::new(badge).size(12.0).color(BRAND_MINT));
                                } else if let Some(ref serr) = self.server_err {
                                    ui.add_space(4.0);
                                    ui.label(RichText::new(serr).size(12.0).color(HEART_RED));
                                }
                                ui.add_space(16.0);
                                if !self.server_bot_username.is_empty() {
                                    if ui
                                        .add_sized(
                                            [290.0, 38.0],
                                            egui::Button::new(
                                                RichText::new(format!("Получить код в @{}", self.server_bot_username))
                                                    .size(13.5)
                                                    .strong(),
                                            )
                                            .fill(BRAND_VIOLET)
                                            .rounding(Rounding::same(12.0)),
                                        )
                                        .clicked()
                                    {
                                        open_url(&format!("https://t.me/{}?start=app_login", self.server_bot_username));
                                    }
                                } else {
                                    ui.label(
                                        RichText::new("Подключи сервер выше или отправь /app своему Telegram-боту FreeWave.")
                                            .size(12.0)
                                            .color(TEXT_SECONDARY),
                                    );
                                }
                                ui.add_space(14.0);
                                ui.label(RichText::new("Введи 6-значный код из бота:").size(13.0).color(TEXT_SECONDARY));
                                ui.add_space(6.0);
                                let edit = ui.add_sized(
                                    [240.0, 36.0],
                                    TextEdit::singleline(&mut self.login_code)
                                        .hint_text("123456")
                                        .horizontal_align(Align::Center),
                                );
                                ui.add_space(12.0);
                                let can_login = !self.login_busy
                                    && self.login_code.trim().len() >= 4
                                    && !self.server_url_input.trim().is_empty();
                                let enter = edit.lost_focus() && ui.input(|i| i.key_pressed(egui::Key::Enter));
                                let clicked = ui
                                    .add_enabled(
                                        can_login,
                                        egui::Button::new(RichText::new(if self.login_busy { "Вхожу..." } else { "Войти" }).size(14.0).strong())
                                            .min_size(Vec2::new(240.0, 38.0))
                                            .fill(BRAND_CORAL)
                                            .rounding(Rounding::same(12.0)),
                                    )
                                    .clicked();
                                if (clicked || enter) && can_login {
                                    let trimmed_srv = self.server_url_input.trim().to_string();
                                    if !trimmed_srv.is_empty()
                                        && ApiClient::normalize_server_url(&trimmed_srv) != self.api.api_base()
                                    {
                                        self.api.set_api_base(&trimmed_srv);
                                    }
                                    self.login_busy = true;
                                    self.login_error = None;
                                    let code = self.login_code.trim().to_string();
                                    let dev = self.connect.device_name.clone();
                                    let api = self.api.clone();
                                    let tx = self.ev_tx.clone();
                                    let ctx_c = ctx.clone();
                                    self.rt.spawn(async move {
                                        match api.exchange_code(&code, &dev).await {
                                            Ok(s) => {
                                                let _ = tx.send(AppEvent::LoginOk(s));
                                            }
                                            Err(e) => {
                                                let _ = tx.send(AppEvent::LoginErr(e));
                                            }
                                        }
                                        ctx_c.request_repaint();
                                    });
                                }
                                if let Some(ref err) = self.login_error {
                                    ui.add_space(10.0);
                                    ui.label(RichText::new(err).size(12.5).color(HEART_RED));
                                }
                            });
                        });
                });
            });
    }

    fn draw_sidebar(&mut self, ctx: &Context) {
        let sess = self.api.session();
        let connect_on = self.connect.is_online();
        let dev_name = self.connect.device_name.clone();

        let compact = ctx.screen_rect().width() < 820.0;
        let side_w = if compact { 164.0 } else { 216.0 };
        egui::SidePanel::left("hm_sidebar")
            .resizable(false)
            .exact_width(side_w)
            .frame(
                Frame::none()
                    .fill(BG_SIDEBAR)
                    .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                    .inner_margin(Margin::symmetric(if compact { 10.0 } else { 14.0 }, 14.0)),
            )
            .show(ctx, |ui| {
                ui.horizontal(|ui| {
                    ui.label(RichText::new("FreeWave").size(if compact { 17.0 } else { 20.0 }).strong().color(TEXT_PRIMARY));
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        let dot_col = if self.online { BRAND_MINT } else { Color32::from_rgb(255, 160, 64) };
                        let (r, _) = ui.allocate_exact_size(Vec2::splat(9.0), Sense::hover());
                        ui.painter().circle_filled(r.center(), 4.5, dot_col);
                    });
                });
                if self.online {
                    ui.label(
                        RichText::new(concat!("Нативный Rust • ", env!("CARGO_PKG_VERSION")))
                            .size(11.0)
                            .color(TEXT_SECONDARY),
                    );
                } else {
                    let tip = self
                        .last_home_err
                        .as_deref()
                        .unwrap_or("Нет ответа от сервера — нажми для повтора");
                    if ui
                        .add(
                            egui::Button::new(
                                RichText::new(if self.home_loading { "Подключаюсь..." } else { "Офлайн-режим • повторить" })
                                    .size(11.0)
                                    .color(Color32::from_rgb(255, 178, 86)),
                            )
                            .frame(false),
                        )
                        .on_hover_text(tip)
                        .clicked()
                    {
                        self.refresh_home(ctx);
                    }
                }
                ui.add_space(16.0);

                let nav_items = [
                    (TabId::Home, "Главная"),
                    (TabId::Library, "Медиатека"),
                    (TabId::Offline, "Офлайн"),
                    (TabId::Search, "Поиск"),
                ];
                for (id, label) in nav_items {
                    let active = self.tab == id && self.detail.is_none();
                    let text = if id == TabId::Offline && !self.offline_tracks.is_empty() {
                        format!("{label} ({})", self.offline_tracks.len())
                    } else {
                        label.to_string()
                    };
                    let btn = egui::Button::new(
                        RichText::new(text)
                            .size(14.0)
                            .strong()
                            .color(if active { Color32::WHITE } else { TEXT_SECONDARY }),
                    )
                    .min_size(Vec2::new(ui.available_width(), 38.0))
                    .fill(if active { Color32::from_rgb(35, 38, 58) } else { Color32::TRANSPARENT })
                    .rounding(Rounding::same(10.0));
                    if ui.add(btn).clicked() {
                        self.tab = id;
                        self.detail = None;
                        self.expanded_player = false;
                    }
                    ui.add_space(4.0);
                }

                ui.add_space(12.0);
                let unseen = self.home.as_ref().map(|h| h.stats.inbox_unseen).unwrap_or(0);
                let inbox_lbl = if unseen > 0 {
                    format!("📥 Входящие ({unseen})")
                } else {
                    "📥 Входящие".to_string()
                };
                if ui
                    .add(
                        egui::Button::new(
                            RichText::new(inbox_lbl)
                                .size(12.5)
                                .color(if unseen > 0 { BRAND_CORAL } else { TEXT_PRIMARY }),
                        )
                        .min_size(Vec2::new(ui.available_width(), 32.0))
                        .fill(if unseen > 0 { Color32::from_rgb(40, 24, 24) } else { Color32::from_rgb(22, 24, 36) })
                        .rounding(Rounding::same(9.0)),
                    )
                    .clicked()
                {
                    self.show_inbox = true;
                    self.load_inbox(ctx);
                }
                ui.add_space(4.0);
                if ui
                    .add(
                        egui::Button::new(RichText::new("＋ Импорт плейлиста").size(12.5).color(BRAND_MINT))
                            .min_size(Vec2::new(ui.available_width(), 32.0))
                            .fill(Color32::from_rgb(22, 24, 36))
                            .rounding(Rounding::same(9.0)),
                    )
                    .clicked()
                {
                    self.import_err = None;
                    self.show_import = true;
                }
                ui.add_space(4.0);
                if ui
                    .add(
                        egui::Button::new(RichText::new("↻ Обновить").size(12.5).color(TEXT_SECONDARY))
                            .min_size(Vec2::new(ui.available_width(), 32.0))
                            .fill(Color32::from_rgb(22, 24, 36))
                            .rounding(Rounding::same(9.0)),
                    )
                    .clicked()
                {
                    self.refresh_home(ctx);
                    self.show_toast("Обновляю медиатеку...");
                }

                // Bottom Connect badge + Profile + Minimize to tray button
                ui.with_layout(Layout::bottom_up(Align::Min), |ui| {
                    let uname = if sess.user_name.is_empty() { "Профиль" } else { &sess.user_name };
                    ui.horizontal(|ui| {
                        let tray_btn_w = 34.0;
                        let prof_w = (ui.available_width() - tray_btn_w - 6.0).max(80.0);
                        if ui
                            .add(
                                egui::Button::new(RichText::new(format!("⚙  {uname}")).size(12.5).color(TEXT_PRIMARY))
                                    .min_size(Vec2::new(prof_w, 36.0))
                                    .fill(BG_CARD)
                                    .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                                    .rounding(Rounding::same(10.0)),
                            )
                            .clicked()
                        {
                            self.show_settings = true;
                        }
                        if ui
                            .add(
                                egui::Button::new(RichText::new("▽").size(14.0).color(TEXT_SECONDARY))
                                    .min_size(Vec2::new(tray_btn_w, 36.0))
                                    .fill(BG_CARD)
                                    .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                                    .rounding(Rounding::same(10.0)),
                            )
                            .on_hover_text("Свернуть в трей")
                            .clicked()
                        {
                            self.hide_to_tray();
                        }
                    });
                    ui.add_space(8.0);

                    Frame::none()
                        .fill(if connect_on {
                            Color32::from_rgba_premultiplied(61, 240, 194, 18)
                        } else {
                            Color32::from_rgb(22, 24, 34)
                        })
                        .stroke(Stroke::new(
                            1.0,
                            if connect_on {
                                Color32::from_rgba_premultiplied(61, 240, 194, 70)
                            } else {
                                BORDER_SUBTLE
                            },
                        ))
                        .rounding(Rounding::same(10.0))
                        .inner_margin(Margin::symmetric(10.0, 7.0))
                        .show(ui, |ui| {
                            ui.set_width(ui.available_width());
                            ui.horizontal(|ui| {
                                let (r, _) = ui.allocate_exact_size(Vec2::splat(8.0), Sense::hover());
                                ui.painter().circle_filled(
                                    r.center(),
                                    4.0,
                                    if connect_on { BRAND_MINT } else { TEXT_SECONDARY },
                                );
                                ui.label(
                                    RichText::new(if connect_on {
                                        format!("Пульт: {dev_name}")
                                    } else {
                                        "Пульт: ожидание...".into()
                                    })
                                    .size(11.5)
                                    .strong()
                                    .color(if connect_on { BRAND_MINT } else { TEXT_SECONDARY }),
                                );
                            });
                        });
                });
            });
    }

    fn draw_player_bar(&mut self, ctx: &Context, snap: &PlayerSnapshot) {
        let Some(ref tr) = snap.current_track else { return };
        let tr = tr.clone();
        let key = tr.unique_key();
        let is_liked = self.is_liked(&tr);
        let is_off = self.offline_keys.contains(&key);

        let win_w = ctx.screen_rect().width();
        let compact = win_w < 820.0;
        let ultra_compact = win_w < 700.0;
        egui::TopBottomPanel::bottom("hm_player_bar")
            .resizable(false)
            .exact_height(84.0)
            .frame(
                Frame::none()
                    .fill(BG_BAR)
                    .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                    .inner_margin(Margin::symmetric(if compact { 10.0 } else { 18.0 }, 10.0)),
            )
            .show(ctx, |ui| {
                ui.columns(3, |cols| {
                    // Left: cover + title/artist + like
                    cols[0].horizontal(|ui| {
                        let cov_resp = ui.scope(|ui| {
                            self.draw_cover(
                                ui,
                                ctx,
                                &key,
                                &tr.cover_proxy_path,
                                if is_off { Some(key.as_str()) } else { None },
                                if compact { 44.0 } else { 56.0 },
                                10.0,
                            );
                        });
                        if cov_resp.response.interact(Sense::click()).clicked() {
                            self.expanded_player = !self.expanded_player;
                        }
                        ui.add_space(6.0);
                        ui.vertical(|ui| {
                            ui.add_space(4.0);
                            if ui
                                .add(
                                    egui::Label::new(RichText::new(&tr.title).size(14.0).strong().color(TEXT_PRIMARY))
                                        .truncate()
                                        .sense(Sense::click()),
                                )
                                .clicked()
                            {
                                self.expanded_player = !self.expanded_player;
                            }
                            if ui
                                .add(
                                    egui::Label::new(RichText::new(&tr.artist).size(12.0).color(TEXT_SECONDARY))
                                        .truncate()
                                        .sense(Sense::click()),
                                )
                                .clicked()
                            {
                                self.open_artist_from(&tr.artist, &tr.title, ctx);
                            }
                            ui.horizontal(|ui| {
                                let hc = if is_liked { HEART_RED } else { TEXT_SECONDARY };
                                if ui
                                    .add(egui::Button::new(RichText::new(if is_liked { "♥" } else { "♡" }).size(15.0).color(hc)).frame(false))
                                    .clicked()
                                {
                                    self.toggle_like(tr.clone(), ctx);
                                }
                                if ui
                                    .add(egui::Button::new(RichText::new("👎").size(12.5).color(TEXT_SECONDARY)).frame(false))
                                    .on_hover_text("Дизлайк и пропустить")
                                    .clicked()
                                {
                                    self.dislike_and_skip(tr.clone());
                                }
                                if ui
                                    .add(egui::Button::new(RichText::new("Волна").size(11.0).color(BRAND_MINT)).frame(false))
                                    .on_hover_text("Запустить волну по треку")
                                    .clicked()
                                {
                                    self.audio.start_wave(
                                        "seed".into(),
                                        tr.artist.clone(),
                                        tr.title.clone(),
                                        Some("Запустил волну по треку".into()),
                                    );
                                }
                            });
                        });
                    });

                    // Center: transport controls + seek bar
                    cols[1].vertical_centered(|ui| {
                        ui.horizontal(|ui| {
                            let show_shuf = !ultra_compact && snap.queue.len() > 1;
                            let ctrl_w = if show_shuf { 164.0 } else { 132.0 };
                            ui.add_space((ui.available_width() - ctrl_w).max(0.0) * 0.5);
                            if show_shuf {
                                if ui
                                    .add(egui::Button::new(RichText::new("⇄").size(15.0).color(TEXT_SECONDARY)).frame(false))
                                    .on_hover_text("Перемешать очередь")
                                    .clicked()
                                {
                                    let n = self.audio.shuffle_queue_keeping_current();
                                    if n > 0 {
                                        self.show_toast(format!("Очередь перемешана ({n} далее)"));
                                    }
                                }
                                ui.add_space(8.0);
                            }
                            if ui
                                .add(egui::Button::new(RichText::new("⏮").size(18.0).color(TEXT_PRIMARY)).frame(false))
                                .clicked()
                            {
                                self.audio.previous_track();
                            }
                            ui.add_space(10.0);
                            let pp_txt = if snap.is_buffering && !snap.is_playing {
                                "…"
                            } else if snap.is_playing {
                                "⏸"
                            } else {
                                "▶"
                            };
                            if ui
                                .add(
                                    egui::Button::new(RichText::new(pp_txt).size(17.0).strong().color(Color32::WHITE))
                                        .min_size(Vec2::splat(36.0))
                                        .fill(BRAND_CORAL)
                                        .rounding(Rounding::same(18.0)),
                                )
                                .clicked()
                            {
                                self.audio.toggle_play_pause();
                            }
                            ui.add_space(10.0);
                            if ui
                                .add(egui::Button::new(RichText::new("⏭").size(18.0).color(TEXT_PRIMARY)).frame(false))
                                .clicked()
                            {
                                self.audio.next_track();
                            }
                        });

                        ui.add_space(4.0);
                        let dur = snap.duration.max(1.0);
                        let mut pos = self.seeking_pos.unwrap_or(snap.position).clamp(0.0, dur);
                        ui.horizontal(|ui| {
                            ui.label(RichText::new(format_duration(pos)).size(11.0).color(TEXT_SECONDARY));
                            let slider_w = (ui.available_width() - 72.0).max(if compact { 48.0 } else { 110.0 });
                            ui.spacing_mut().slider_width = slider_w;
                            let sresp = ui.add(
                                egui::Slider::new(&mut pos, 0.0..=dur)
                                    .show_value(false)
                                    .trailing_fill(true),
                            );
                            if sresp.dragged() {
                                self.seeking_pos = Some(pos);
                            } else if sresp.drag_stopped() || (sresp.changed() && !sresp.dragged()) {
                                self.seeking_pos = None;
                                self.audio.seek(pos);
                            }
                            ui.label(RichText::new(format_duration(dur)).size(11.0).color(TEXT_SECONDARY));
                        });
                    });

                    // Right: download, volume, expand/queue
                    cols[2].with_layout(Layout::right_to_left(Align::Center), |ui| {
                        let exp_lbl = if compact {
                            if self.expanded_player { "▼" } else { "▲" }
                        } else if self.expanded_player {
                            "▼ Скрыть"
                        } else {
                            "▲ Очередь"
                        };
                        if ui
                            .add(
                                egui::Button::new(RichText::new(exp_lbl).size(12.0).color(TEXT_PRIMARY))
                                    .fill(BG_CARD)
                                    .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                                    .rounding(Rounding::same(9.0)),
                            )
                            .on_hover_text(if self.expanded_player { "Скрыть очередь" } else { "Показать очередь" })
                            .clicked()
                        {
                            self.expanded_player = !self.expanded_player;
                        }
                        ui.add_space(if compact { 4.0 } else { 8.0 });
                        let mut vol = snap.volume;
                        ui.spacing_mut().slider_width = if ultra_compact { 52.0 } else if compact { 66.0 } else { 88.0 };
                        if ui
                            .add(egui::Slider::new(&mut vol, 0.0..=1.0).show_value(false).trailing_fill(true))
                            .changed()
                        {
                            self.audio.set_volume(vol);
                        }
                        if !ultra_compact {
                            ui.label(RichText::new(format!("{}%", (vol * 100.0).round() as i32)).size(11.0).color(TEXT_SECONDARY));
                        }
                        ui.add_space(if compact { 4.0 } else { 6.0 });
                        let eq_on = self.audio.eq_enabled();
                        let eq_btn = egui::Button::new(
                            RichText::new("EQ")
                                .size(11.5)
                                .strong()
                                .color(if eq_on { Color32::BLACK } else { TEXT_SECONDARY }),
                        )
                        .fill(if eq_on { BRAND_MINT } else { BG_CARD })
                        .stroke(Stroke::new(
                            1.0_f32,
                            if eq_on { BRAND_MINT } else { BORDER_SUBTLE },
                        ))
                        .rounding(Rounding::same(8.0));
                        if ui
                            .add(eq_btn)
                            .on_hover_text(if eq_on { "Эквалайзер (включён)" } else { "Эквалайзер" })
                            .clicked()
                        {
                            self.show_eq = !self.show_eq;
                        }
                        ui.add_space(4.0);
                        if !is_off {
                            if ui
                                .add(egui::Button::new(RichText::new("↓").size(15.0).color(TEXT_SECONDARY)).frame(false))
                                .on_hover_text("Скачать трек")
                                .clicked()
                            {
                                self.download_track(tr.clone(), ctx);
                            }
                        }
                    });
                });
            });
    }

    fn draw_expanded_player(&mut self, ui: &mut egui::Ui, ctx: &Context, snap: &PlayerSnapshot) {
        let Some(ref tr) = snap.current_track else {
            self.expanded_player = false;
            return;
        };
        let tr = tr.clone();
        let key = tr.unique_key();
        let is_off = self.offline_keys.contains(&key);

        ui.horizontal(|ui| {
            if ui
                .add(
                    egui::Button::new(RichText::new("← Назад").size(13.0).color(TEXT_PRIMARY))
                        .fill(BG_CARD)
                        .rounding(Rounding::same(9.0)),
                )
                .clicked()
            {
                self.expanded_player = false;
            }
            ui.add_space(10.0);
            ui.label(RichText::new(tr.quality_label()).size(11.5).strong().color(BRAND_MINT));
            if let Some(ref wlbl) = snap.active_wave_label {
                ui.add_space(10.0);
                Frame::none()
                    .fill(Color32::from_rgba_premultiplied(61, 240, 194, 24))
                    .stroke(Stroke::new(1.0_f32, Color32::from_rgba_premultiplied(61, 240, 194, 90)))
                    .rounding(Rounding::same(10.0))
                    .inner_margin(Margin::symmetric(8.0, 2.0))
                    .show(ui, |ui| {
                        ui.label(RichText::new(format!("≈ {wlbl}")).size(11.5).strong().color(BRAND_MINT));
                    });
            }
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                if ui
                    .add(
                        egui::Button::new(RichText::new("✉ Поделиться").size(12.5).color(TEXT_PRIMARY))
                            .fill(BG_CARD)
                            .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                            .rounding(Rounding::same(9.0)),
                    )
                    .clicked()
                {
                    self.open_share_modal(ShareModalTarget::Track(tr.clone()), ctx);
                }
            });
        });
        ui.add_space(18.0);

        ui.columns(2, |cols| {
            cols[0].vertical_centered(|ui| {
                ui.add_space(12.0);
                self.draw_cover(
                    ui,
                    ctx,
                    &key,
                    &tr.cover_proxy_path,
                    if is_off { Some(key.as_str()) } else { None },
                    240.0,
                    18.0,
                );
                ui.add_space(16.0);
                ui.label(RichText::new(&tr.title).size(22.0).strong().color(TEXT_PRIMARY));
                ui.add_space(4.0);
                if ui
                    .add(egui::Label::new(RichText::new(&tr.artist).size(15.0).color(TEXT_SECONDARY)).sense(Sense::click()))
                    .clicked()
                {
                    self.open_artist_from(&tr.artist, &tr.title, ctx);
                }
                ui.add_space(14.0);
                ui.horizontal(|ui| {
                    ui.add_space((ui.available_width() - 260.0).max(0.0) * 0.5);
                    if ui
                        .add(
                            egui::Button::new(RichText::new("К артисту").size(12.5))
                                .fill(BG_CARD)
                                .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                                .rounding(Rounding::same(10.0)),
                        )
                        .clicked()
                    {
                        self.open_artist_from(&tr.artist, &tr.title, ctx);
                    }
                    if ui
                        .add(
                            egui::Button::new(RichText::new("К альбому").size(12.5))
                                .fill(BG_CARD)
                                .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                                .rounding(Rounding::same(10.0)),
                        )
                        .clicked()
                    {
                        self.open_detail(DetailView::TrackAlbum(tr.clone()), ctx);
                    }
                    if ui
                        .add(
                            egui::Button::new(RichText::new("Волна").size(12.5).color(Color32::BLACK))
                                .fill(BRAND_MINT)
                                .rounding(Rounding::same(10.0)),
                        )
                        .clicked()
                    {
                        self.audio.start_wave(
                            "seed".into(),
                            tr.artist.clone(),
                            tr.title.clone(),
                            Some("Запустил волну по треку".into()),
                        );
                    }
                });
            });

            cols[1].vertical(|ui| {
                ui.horizontal(|ui| {
                    ui.label(
                        RichText::new(format!("Очередь воспроизведения ({})", snap.queue.len()))
                            .size(16.0)
                            .strong()
                            .color(TEXT_PRIMARY),
                    );
                    if snap.queue.len() > 1 {
                        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                            if ui
                                .add(
                                    egui::Button::new(RichText::new("⇄ Перемешать").size(12.0).color(TEXT_PRIMARY))
                                        .fill(BG_CARD)
                                        .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                                        .rounding(Rounding::same(9.0)),
                                )
                                .clicked()
                            {
                                let n = self.audio.shuffle_queue_keeping_current();
                                if n > 0 {
                                    self.show_toast(format!("Очередь перемешана ({n} далее)"));
                                }
                            }
                        });
                    }
                });
                ui.add_space(8.0);
                ScrollArea::vertical()
                    .id_salt("queue_scroll")
                    .auto_shrink([false, false])
                    .show(ui, |ui| {
                        let q = snap.queue.clone();
                        self.draw_virtual_track_list(ui, ctx, &q, snap, false, true);
                    });
            });
        });
    }

    fn draw_home(&mut self, ui: &mut egui::Ui, ctx: &Context, snap: &PlayerSnapshot) {
        let modes = self
            .home
            .as_ref()
            .filter(|h| !h.wave_modes.is_empty())
            .map(|h| h.wave_modes.clone())
            .unwrap_or_else(default_wave_modes);

        // Hero Wave card
        Frame::none()
            .fill(Color32::from_rgb(24, 22, 38))
            .stroke(Stroke::new(1.0_f32, Color32::from_rgba_premultiplied(255, 107, 54, 75)))
            .rounding(Rounding::same(20.0))
            .inner_margin(Margin::same(22.0))
            .show(ui, |ui| {
                ui.set_width(ui.available_width());
                ui.horizontal(|ui| {
                    ui.vertical(|ui| {
                        ui.label(RichText::new("МОЯ ВОЛНА").size(11.5).strong().color(BRAND_CORAL));
                        ui.add_space(4.0);
                        ui.label(RichText::new("Бесконечный поток под твой вкус").size(22.0).strong().color(TEXT_PRIMARY));
                        if let Some(ref h) = self.home {
                            if h.stats.favorites_count > 0 {
                                ui.add_space(4.0);
                                ui.label(
                                    RichText::new(format!("{} любимых • {} в кэше", h.stats.favorites_count, h.stats.cached_tracks))
                                        .size(12.5)
                                        .color(TEXT_SECONDARY),
                                );
                            }
                        }
                    });
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        let lbl = if snap.is_starting_wave { "Подбираю..." } else { "▶ Запустить Поток" };
                        if ui
                            .add_enabled(
                                !snap.is_starting_wave,
                                egui::Button::new(RichText::new(lbl).size(14.5).strong().color(Color32::WHITE))
                                    .min_size(Vec2::new(186.0, 44.0))
                                    .fill(BRAND_CORAL)
                                    .rounding(Rounding::same(22.0)),
                            )
                            .clicked()
                        {
                            self.audio
                                .start_wave(self.selected_wave_mode.clone(), String::new(), String::new(), None);
                        }
                    });
                });

                ui.add_space(14.0);
                ui.horizontal_wrapped(|ui| {
                    for m in &modes {
                        let sel = self.selected_wave_mode == m.id;
                        let fill = if sel { BRAND_VIOLET } else { BG_CARD };
                        if ui
                            .add(
                                egui::Button::new(RichText::new(&m.title).size(12.5).strong().color(TEXT_PRIMARY))
                                    .fill(fill)
                                    .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                                    .rounding(Rounding::same(16.0)),
                            )
                            .on_hover_text(&m.subtitle)
                            .clicked()
                        {
                            self.selected_wave_mode = m.id.clone();
                            self.audio.start_wave(m.id.clone(), String::new(), String::new(), None);
                        }
                    }
                });
            });

        // New releases row
        if !self.releases.is_empty() {
            ui.add_space(22.0);
            ui.label(RichText::new("Новые релизы").size(18.0).strong().color(TEXT_PRIMARY));
            ui.add_space(8.0);
            let rels = self.releases.clone();
            ScrollArea::horizontal().id_salt("releases_row").show(ui, |ui| {
                ui.horizontal(|ui| {
                    for rel in &rels {
                        let card = Frame::none()
                            .fill(BG_CARD)
                            .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                            .rounding(Rounding::same(14.0))
                            .inner_margin(Margin::same(10.0))
                            .show(ui, |ui| {
                                ui.set_width(142.0);
                                self.draw_cover(
                                    ui,
                                    ctx,
                                    &format!("rel:{}", rel.album_id),
                                    &rel.cover_proxy_path,
                                    None,
                                    142.0,
                                    10.0,
                                );
                                ui.add_space(6.0);
                                ui.add(egui::Label::new(RichText::new(&rel.title).size(13.0).strong().color(TEXT_PRIMARY)).truncate());
                                ui.add(egui::Label::new(RichText::new(&rel.artist).size(11.5).color(TEXT_SECONDARY)).truncate());
                                ui.label(
                                    RichText::new(format!("{} • {}", release_type_badge(&rel.record_type), rel.release_date))
                                        .size(10.5)
                                        .color(BRAND_MINT),
                                );
                            });
                        if card.response.interact(Sense::click()).clicked() {
                            self.open_detail(DetailView::Release(rel.clone()), ctx);
                        }
                        ui.add_space(6.0);
                    }
                });
            });
        }

        // Recent & Favorites preview
        if let Some(h) = self.home.clone() {
            if !h.recent.is_empty() {
                ui.add_space(22.0);
                ui.label(RichText::new("Недавние").size(18.0).strong().color(TEXT_PRIMARY));
                ui.add_space(8.0);
                Frame::none()
                    .fill(BG_CARD)
                    .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                    .rounding(Rounding::same(16.0))
                    .inner_margin(Margin::same(10.0))
                    .show(ui, |ui| {
                        for tr in h.recent.iter().take(10) {
                            self.draw_track_row(ui, ctx, tr, &h.recent, snap, false, false);
                        }
                    });
            }

            if !h.favorites_preview.is_empty() {
                ui.add_space(22.0);
                ui.horizontal(|ui| {
                    ui.label(RichText::new("Любимые").size(18.0).strong().color(TEXT_PRIMARY));
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        if ui.add(egui::Button::new(RichText::new("Все →").color(BRAND_CORAL)).frame(false)).clicked() {
                            self.open_detail(DetailView::Favorites, ctx);
                        }
                    });
                });
                ui.add_space(8.0);
                Frame::none()
                    .fill(BG_CARD)
                    .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                    .rounding(Rounding::same(16.0))
                    .inner_margin(Margin::same(10.0))
                    .show(ui, |ui| {
                        for tr in h.favorites_preview.iter().take(10) {
                            self.draw_track_row(ui, ctx, tr, &h.favorites_preview, snap, false, false);
                        }
                    });
            }
        }
    }

    fn draw_library(&mut self, ui: &mut egui::Ui, ctx: &Context) {
        ui.label(RichText::new("Медиатека").size(22.0).strong().color(TEXT_PRIMARY));
        ui.add_space(14.0);

        let fav_count = self
            .home
            .as_ref()
            .map(|h| h.stats.favorites_count)
            .unwrap_or(0);
        let fav_card = Frame::none()
            .fill(Color32::from_rgb(38, 22, 34))
            .stroke(Stroke::new(1.0_f32, Color32::from_rgba_premultiplied(255, 61, 107, 90)))
            .rounding(Rounding::same(16.0))
            .inner_margin(Margin::same(18.0))
            .show(ui, |ui| {
                ui.set_width(ui.available_width());
                ui.horizontal(|ui| {
                    ui.label(RichText::new("♥").size(26.0).color(HEART_RED));
                    ui.add_space(10.0);
                    ui.vertical(|ui| {
                        ui.label(RichText::new("Любимые треки").size(17.0).strong().color(TEXT_PRIMARY));
                        ui.label(RichText::new(format!("{fav_count} треков")).size(12.5).color(TEXT_SECONDARY));
                    });
                });
            });
        if fav_card.response.interact(Sense::click()).clicked() {
            self.open_detail(DetailView::Favorites, ctx);
        }

        ui.add_space(18.0);
        ui.label(RichText::new("Плейлисты").size(17.0).strong().color(TEXT_PRIMARY));
        ui.add_space(10.0);

        let pls = self.playlists.clone();
        if pls.is_empty() {
            ui.label(RichText::new("Плейлистов пока нет").color(TEXT_SECONDARY));
            return;
        }
        let cols = ((ui.available_width() / 220.0).floor() as usize).clamp(2, 5);
        egui::Grid::new("playlists_grid")
            .num_columns(cols)
            .spacing([12.0, 12.0])
            .show(ui, |ui| {
                for (idx, pl) in pls.iter().filter(|p| p.source != "favorites").enumerate() {
                    let card = Frame::none()
                        .fill(BG_CARD)
                        .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                        .rounding(Rounding::same(14.0))
                        .inner_margin(Margin::same(12.0))
                        .show(ui, |ui| {
                            ui.set_width(190.0);
                            let cov = pl.covers.first().map(|s| s.as_str()).unwrap_or("");
                            self.draw_cover(ui, ctx, &format!("pl:{}", pl.id), cov, None, 166.0, 10.0);
                            ui.add_space(8.0);
                            ui.add(egui::Label::new(RichText::new(&pl.title).size(13.5).strong().color(TEXT_PRIMARY)).truncate());
                            ui.label(RichText::new(format!("{} треков", pl.total_count)).size(11.5).color(TEXT_SECONDARY));
                        });
                    if card.response.interact(Sense::click()).clicked() {
                        self.open_detail(DetailView::Playlist(pl.clone()), ctx);
                    }
                    if (idx + 1) % cols == 0 {
                        ui.end_row();
                    }
                }
            });
    }

    fn draw_offline(&mut self, ui: &mut egui::Ui, ctx: &Context, snap: &PlayerSnapshot) {
        ui.horizontal(|ui| {
            ui.label(RichText::new("Офлайн на компьютере").size(22.0).strong().color(TEXT_PRIMARY));
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                ui.label(
                    RichText::new(format!("{} треков • {}", self.offline_tracks.len(), format_bytes(self.offline_bytes)))
                        .size(12.5)
                        .color(BRAND_MINT),
                );
            });
        });
        ui.add_space(14.0);

        let list = self.offline_tracks.clone();
        if list.is_empty() {
            ui.label(RichText::new("Пока ничего не скачано. Жми ↓ рядом с любым треком или «Скачать всё» в плейлисте.").color(TEXT_SECONDARY));
            return;
        }
        ui.horizontal_wrapped(|ui| {
            if ui
                .add(
                    egui::Button::new(RichText::new("▶ Слушать всё офлайн").size(13.5).strong().color(Color32::WHITE))
                        .fill(BRAND_CORAL)
                        .rounding(Rounding::same(12.0)),
                )
                .clicked()
            {
                self.audio.play(list[0].clone(), Some(list.clone()), None);
            }
            if list.len() > 1 {
                if ui
                    .add(
                        egui::Button::new(RichText::new("⇄ Перемешать").size(13.0).color(TEXT_PRIMARY))
                            .fill(BG_CARD)
                            .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                            .rounding(Rounding::same(12.0)),
                    )
                    .clicked()
                {
                    self.audio.play_shuffled(list.clone());
                    self.show_toast("Случайный порядок офлайн");
                }
            }
        });
        ui.add_space(12.0);
        self.draw_virtual_track_list(ui, ctx, &list, snap, true, false);
    }

    fn draw_search(&mut self, ui: &mut egui::Ui, ctx: &Context, snap: &PlayerSnapshot) {
        ui.label(RichText::new("Поиск").size(22.0).strong().color(TEXT_PRIMARY));
        ui.add_space(10.0);

        let resp = ui.add_sized(
            [ui.available_width().min(560.0), 38.0],
            TextEdit::singleline(&mut self.search_query).hint_text("Трек, артист или альбом..."),
        );
        if resp.changed() {
            if self.search_query.trim().is_empty() {
                self.search_result = None;
                self.last_sent_query.clear();
                self.search_debounce_at = None;
            } else {
                self.search_debounce_at = Some(Instant::now() + Duration::from_millis(320));
            }
        }
        ui.add_space(8.0);
        ui.horizontal_wrapped(|ui| {
            for chip in ["NLE Choppa", "Kizaru", "Three 6 Mafia", "Polo G", "Miyagi"] {
                if ui
                    .add(
                        egui::Button::new(RichText::new(chip).size(12.0).color(TEXT_SECONDARY))
                            .fill(BG_CARD)
                            .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                            .rounding(Rounding::same(14.0)),
                    )
                    .clicked()
                {
                    self.search_query = chip.into();
                    self.search_debounce_at = Some(Instant::now());
                }
            }
        });

        ui.add_space(14.0);
        if self.search_busy {
            ui.horizontal(|ui| {
                ui.spinner();
                ui.label(RichText::new("Ищу...").color(TEXT_SECONDARY));
            });
            return;
        }

        if let Some(res) = self.search_result.clone() {
            if !res.artists.is_empty() {
                ui.label(RichText::new("Артисты").size(16.0).strong().color(TEXT_PRIMARY));
                ui.add_space(8.0);
                ScrollArea::horizontal().id_salt("search_artists").show(ui, |ui| {
                    ui.horizontal(|ui| {
                        for art in &res.artists {
                            let card = Frame::none()
                                .fill(BG_CARD)
                                .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                                .rounding(Rounding::same(14.0))
                                .inner_margin(Margin::same(10.0))
                                .show(ui, |ui| {
                                    ui.set_width(126.0);
                                    self.draw_cover(
                                        ui,
                                        ctx,
                                        &format!("art:{}:{}", art.artist_id, art.name),
                                        &art.picture_proxy_path,
                                        None,
                                        106.0,
                                        53.0,
                                    );
                                    ui.add_space(6.0);
                                    ui.add(egui::Label::new(RichText::new(&art.name).size(12.5).strong().color(TEXT_PRIMARY)).truncate());
                                });
                            if card.response.interact(Sense::click()).clicked() {
                                self.open_detail(DetailView::Artist(art.clone()), ctx);
                            }
                        }
                    });
                });
                ui.add_space(16.0);
            }

            if !res.tracks.is_empty() {
                ui.label(RichText::new("Треки").size(16.0).strong().color(TEXT_PRIMARY));
                ui.add_space(8.0);
                self.draw_virtual_track_list(ui, ctx, &res.tracks, snap, false, false);
            }
        }
    }

    fn draw_detail(&mut self, ui: &mut egui::Ui, ctx: &Context, view: DetailView, snap: &PlayerSnapshot) {
        ui.horizontal(|ui| {
            if ui
                .add(
                    egui::Button::new(RichText::new("← Назад").size(13.0).color(TEXT_PRIMARY))
                        .fill(BG_CARD)
                        .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                        .rounding(Rounding::same(9.0)),
                )
                .clicked()
            {
                self.detail = None;
                return;
            }
        });
        ui.add_space(14.0);

        let (title, subtitle, cover_key, cover_path, wave_artist) = match &view {
            DetailView::Favorites => {
                let home_favs = self.home.as_ref().map(|h| h.stats.favorites_count).unwrap_or(0);
                let cnt = if self.detail_tracks.is_empty() { home_favs as usize } else { self.detail_tracks.len() };
                (
                    "Любимые треки".to_string(),
                    format!("{cnt} треков"),
                    String::new(),
                    String::new(),
                    None,
                )
            }
            DetailView::Playlist(pl) => (
                pl.title.clone(),
                format!("{} треков", self.detail_tracks.len().max(pl.total_count)),
                format!("pl:{}", pl.id),
                pl.covers.first().cloned().unwrap_or_default(),
                None,
            ),
            DetailView::Release(rel) => (
                self.detail_release.as_ref().map(|r| r.title.clone()).unwrap_or_else(|| rel.title.clone()),
                format!(
                    "{} • {}",
                    self.detail_release.as_ref().map(|r| r.artist.clone()).unwrap_or_else(|| rel.artist.clone()),
                    rel.release_date
                ),
                format!("rel:{}", rel.album_id),
                rel.cover_proxy_path.clone(),
                None,
            ),
            DetailView::TrackAlbum(tr) => (
                self.detail_release.as_ref().map(|r| r.title.clone()).unwrap_or_else(|| tr.album.clone()),
                self.detail_release.as_ref().map(|r| r.artist.clone()).unwrap_or_else(|| tr.artist.clone()),
                format!("alb:{}", tr.unique_key()),
                self.detail_release.as_ref().map(|r| r.cover_proxy_path.clone()).unwrap_or_else(|| tr.cover_proxy_path.clone()),
                None,
            ),
            DetailView::Artist(art) => {
                let nm = self.detail_artist.as_ref().map(|a| a.artist.name.clone()).filter(|s| !s.is_empty()).unwrap_or_else(|| art.name.clone());
                let cp = self.detail_artist.as_ref().map(|a| a.artist.picture_proxy_path.clone()).filter(|s| !s.is_empty()).unwrap_or_else(|| art.picture_proxy_path.clone());
                (
                    nm.clone(),
                    format!("Артист • {} треков", self.detail_tracks.len()),
                    format!("art:{}:{}", art.artist_id, nm),
                    cp,
                    Some(nm),
                )
            }
        };

        ui.horizontal(|ui| {
            if !cover_path.is_empty() {
                self.draw_cover(ui, ctx, &cover_key, &cover_path, None, 108.0, 14.0);
                ui.add_space(14.0);
            }
            ui.vertical(|ui| {
                ui.label(RichText::new(&title).size(24.0).strong().color(TEXT_PRIMARY));
                ui.label(RichText::new(&subtitle).size(13.0).color(TEXT_SECONDARY));
                ui.add_space(10.0);
                let is_favorites_view = match &view {
                    DetailView::Favorites => true,
                    DetailView::Playlist(pl) => pl.source == "favorites",
                    _ => false,
                };
                let show_like_all = !is_favorites_view;
                let show_save_playlist = matches!(view, DetailView::Release(_) | DetailView::TrackAlbum(_));
                let all_already_liked = show_like_all
                    && !self.detail_tracks.is_empty()
                    && self.detail_tracks.iter().all(|t| self.is_liked(t));
                ui.horizontal_wrapped(|ui| {
                    if !self.detail_tracks.is_empty() {
                        if ui
                            .add(
                                egui::Button::new(RichText::new("▶ Слушать").size(13.5).strong().color(Color32::WHITE))
                                    .fill(BRAND_CORAL)
                                    .rounding(Rounding::same(12.0)),
                            )
                            .clicked()
                        {
                            let list: Vec<Track> = if self.online {
                                self.detail_tracks.clone()
                            } else {
                                self.detail_tracks
                                    .iter()
                                    .filter(|t| self.offline_keys.contains(&t.unique_key()))
                                    .cloned()
                                    .collect()
                            };
                            if let Some(first) = list.first().cloned() {
                                self.audio.play(first, Some(list), None);
                            } else {
                                self.show_toast("Нет скачанных треков");
                            }
                        }
                        if self.detail_tracks.len() > 1 {
                            if ui
                                .add(
                                    egui::Button::new(RichText::new("⇄ Перемешать").size(13.0).color(TEXT_PRIMARY))
                                        .fill(BG_CARD)
                                        .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                                        .rounding(Rounding::same(12.0)),
                                )
                                .on_hover_text("Воспроизвести весь список в случайном порядке")
                                .clicked()
                            {
                                let list: Vec<Track> = if self.online {
                                    self.detail_tracks.clone()
                                } else {
                                    self.detail_tracks
                                        .iter()
                                        .filter(|t| self.offline_keys.contains(&t.unique_key()))
                                        .cloned()
                                        .collect()
                                };
                                if list.is_empty() {
                                    self.show_toast("Нет скачанных треков");
                                } else {
                                    self.audio.play_shuffled(list);
                                    self.show_toast("Случайный порядок включён");
                                }
                            }
                        }
                        if show_save_playlist {
                            let is_saved = self.detail_saved_playlist_id > 0;
                            let lbl = if self.save_playlist_busy {
                                "Сохраняю..."
                            } else if is_saved {
                                "♥ В медиатеке"
                            } else {
                                "♡ В медиатеку"
                            };
                            if ui
                                .add_enabled(
                                    !self.save_playlist_busy,
                                    egui::Button::new(
                                        RichText::new(lbl)
                                            .size(13.0)
                                            .color(if is_saved { HEART_RED } else { TEXT_PRIMARY }),
                                    )
                                    .fill(if is_saved { Color32::from_rgb(38, 22, 34) } else { BG_CARD })
                                    .stroke(Stroke::new(
                                        1.0_f32,
                                        if is_saved { Color32::from_rgba_premultiplied(255, 61, 107, 110) } else { BORDER_SUBTLE },
                                    ))
                                    .rounding(Rounding::same(12.0)),
                                )
                                .on_hover_text("Сохранить или убрать весь альбом из Медиатеки")
                                .clicked()
                            {
                                let list = self.detail_tracks.clone();
                                self.toggle_save_detail_playlist(&view, &list, ctx);
                            }
                        }
                        if show_like_all {
                            let lbl = if self.batch_like_busy {
                                "♥ Добавляю..."
                            } else if all_already_liked {
                                "♥ Все в Любимых"
                            } else {
                                "♥ Всё в Любимые"
                            };
                            let txt_col = if all_already_liked { HEART_RED } else { TEXT_PRIMARY };
                            if ui
                                .add_enabled(
                                    !self.batch_like_busy,
                                    egui::Button::new(RichText::new(lbl).size(13.0).color(txt_col))
                                        .fill(if all_already_liked { Color32::from_rgb(38, 22, 34) } else { BG_CARD })
                                        .stroke(Stroke::new(
                                            1.0_f32,
                                            if all_already_liked { Color32::from_rgba_premultiplied(255, 61, 107, 110) } else { BORDER_SUBTLE },
                                        ))
                                        .rounding(Rounding::same(12.0)),
                                )
                                .on_hover_text("Добавить все треки плейлиста в Любимые")
                                .clicked()
                            {
                                let list = self.detail_tracks.clone();
                                self.like_all_detail(&view, &list, ctx);
                            }
                        }
                        if ui
                            .add(
                                egui::Button::new(RichText::new("↓ Скачать всё").size(13.0).color(TEXT_PRIMARY))
                                    .fill(BG_CARD)
                                    .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                                    .rounding(Rounding::same(12.0)),
                            )
                            .clicked()
                        {
                            let list = self.detail_tracks.clone();
                            self.download_batch(title.clone(), list, ctx);
                        }
                        if let DetailView::Playlist(ref pl) = view {
                            if pl.id > 0 && pl.source != "favorites" {
                                if pl.has_source_url {
                                    let s_lbl = if self.sync_busy { "↻ Обновляю..." } else { "↻ Синхр." };
                                    if ui
                                        .add_enabled(
                                            !self.sync_busy,
                                            egui::Button::new(RichText::new(s_lbl).size(13.0).color(BRAND_MINT))
                                                .fill(BG_CARD)
                                                .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                                                .rounding(Rounding::same(12.0)),
                                        )
                                        .clicked()
                                    {
                                        self.trigger_sync_playlist(pl.id, None, ctx);
                                    }
                                }
                                if ui
                                    .add(
                                        egui::Button::new(RichText::new("✉ Поделиться").size(13.0).color(BRAND_CORAL))
                                            .fill(BG_CARD)
                                            .stroke(Stroke::new(1.0_f32, BORDER_SUBTLE))
                                            .rounding(Rounding::same(12.0)),
                                    )
                                    .clicked()
                                {
                                    self.open_share_modal(ShareModalTarget::Playlist(pl.clone()), ctx);
                                }
                            }
                        }
                    }
                    if self.detail_tracks.is_empty() && wave_artist.is_none() {
                        ui.allocate_space(Vec2::new(1.0, 28.0));
                    }
                    if let Some(art_name) = wave_artist {
                        if ui
                            .add(
                                egui::Button::new(RichText::new("≈ Волна по артисту").size(13.0).strong().color(Color32::BLACK))
                                    .fill(BRAND_MINT)
                                    .rounding(Rounding::same(12.0)),
                            )
                            .clicked()
                        {
                            self.audio.start_wave(
                                "seed".into(),
                                art_name.clone(),
                                String::new(),
                                Some(format!("Волна по {art_name}")),
                            );
                        }
                    }
                });
            });
        });

        ui.add_space(16.0);
        if self.detail_loading {
            ui.horizontal(|ui| {
                ui.spinner();
                ui.label(RichText::new("Загрузка...").color(TEXT_SECONDARY));
            });
            return;
        }
        if let Some(ref err) = self.detail_error {
            ui.label(RichText::new(err).color(HEART_RED));
            return;
        }
        if !self.online && !self.detail_tracks.is_empty() {
            let off_cnt = self
                .detail_tracks
                .iter()
                .filter(|t| self.offline_keys.contains(&t.unique_key()))
                .count();
            Frame::none()
                .fill(Color32::from_rgba_premultiplied(255, 160, 64, 24))
                .stroke(Stroke::new(1.0_f32, Color32::from_rgba_premultiplied(255, 160, 64, 80)))
                .rounding(Rounding::same(10.0))
                .inner_margin(Margin::symmetric(12.0, 6.0))
                .show(ui, |ui| {
                    ui.label(
                        RichText::new(format!("Офлайн-режим • доступно {off_cnt} скачанных треков"))
                            .size(12.5)
                            .color(Color32::from_rgb(255, 192, 112)),
                    );
                });
            ui.add_space(10.0);
        }
        let tracks = self.detail_tracks.clone();
        self.draw_virtual_track_list(ui, ctx, &tracks, snap, false, false);
    }

    fn draw_modals(&mut self, ctx: &Context, snap: &PlayerSnapshot) {
        if self.show_settings {
            let mut open = self.show_settings;
            let sess = self.api.session();
            egui::Window::new("Настройки FreeWave")
                .open(&mut open)
                .collapsible(false)
                .resizable(false)
                .anchor(egui::Align2::CENTER_CENTER, Vec2::ZERO)
                .show(ctx, |ui| {
                    ui.set_min_width(340.0);
                    ui.label(RichText::new(if sess.user_name.is_empty() { "Слушатель" } else { &sess.user_name }).size(16.0).strong());
                    if !sess.user_handle.is_empty() {
                        ui.label(RichText::new(&sess.user_handle).size(12.5).color(TEXT_SECONDARY));
                    }
                    ui.separator();
                    ui.label(RichText::new("Кроссфейд между треками").size(13.5).strong());
                    ui.horizontal(|ui| {
                        for (val, lbl) in [(0.0f32, "Выкл"), (2.0, "2 с"), (4.0, "4 с"), (6.0, "6 с")] {
                            let sel = (snap.crossfade_secs - val).abs() < 0.2;
                            if ui
                                .add(
                                    egui::Button::new(lbl)
                                        .fill(if sel { BRAND_CORAL } else { BG_CARD_HOVER })
                                        .rounding(Rounding::same(8.0)),
                                )
                                .clicked()
                            {
                                self.audio.set_crossfade(val);
                            }
                        }
                    });
                    ui.add_space(10.0);
                    ui.label(RichText::new("Эквалайзер").size(13.5).strong());
                    let eq_st = self.audio.eq_state();
                    ui.horizontal(|ui| {
                        let status_txt = if eq_st.enabled {
                            format!("Вкл • {}", crate::eq::preset_label(&eq_st.preset))
                        } else {
                            "Выключен".to_string()
                        };
                        ui.label(
                            RichText::new(status_txt)
                                .size(12.5)
                                .color(if eq_st.enabled { BRAND_MINT } else { TEXT_SECONDARY }),
                        );
                        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                            if ui
                                .add(
                                    egui::Button::new(RichText::new("Настроить EQ").color(TEXT_PRIMARY))
                                        .fill(BG_CARD_HOVER)
                                        .rounding(Rounding::same(8.0)),
                                )
                                .clicked()
                            {
                                self.show_eq = true;
                            }
                        });
                    });
                    ui.add_space(10.0);
                    ui.label(RichText::new("Окно и системный трей").size(13.5).strong());
                    if ui
                        .checkbox(&mut self.tray_on_close, "Сворачивать в трей при закрытии (×)")
                        .changed()
                    {
                        self.save_tray_prefs();
                    }
                    if ui
                        .checkbox(&mut self.tray_on_minimize, "Сворачивать в трей при минимизации (—)")
                        .changed()
                    {
                        self.save_tray_prefs();
                    }
                    ui.add_space(10.0);
                    ui.label(
                        RichText::new(format!(
                            "Офлайн-кэш: {} треков ({})\nЗагрузки всегда в максимальном качестве (320k MP3 / 256k AAC без пережатия)",
                            self.offline_tracks.len(),
                            format_bytes(self.offline_bytes)
                        ))
                        .size(12.5)
                        .color(TEXT_SECONDARY),
                    );
                    if !self.offline_tracks.is_empty() {
                        if ui.button("Очистить офлайн-кэш").clicked() {
                            self.api.storage.clear_offline_all();
                            self.offline_tracks.clear();
                            self.offline_keys.clear();
                            self.offline_bytes = 0;
                            self.show_toast("Офлайн-кэш очищен");
                        }
                    }
                    ui.separator();
                    ui.horizontal(|ui| {
                        if ui
                            .add(egui::Button::new(RichText::new("Свернуть в трей").color(TEXT_PRIMARY)).fill(BG_CARD_HOVER))
                            .clicked()
                        {
                            self.show_settings = false;
                            self.hide_to_tray();
                        }
                        if ui
                            .add(egui::Button::new(RichText::new("Закрыть приложение").color(TEXT_SECONDARY)).fill(BG_CARD_HOVER))
                            .clicked()
                        {
                            tray::request_quit();
                            self.persist_window_geometry_now();
                            ctx.send_viewport_cmd(egui::ViewportCommand::Close);
                        }
                    });
                    ui.add_space(6.0);
                    if ui
                        .add(egui::Button::new(RichText::new("Выйти из аккаунта").color(HEART_RED)).fill(BG_CARD_HOVER))
                        .clicked()
                    {
                        self.audio.stop();
                        self.connect.stop(self.rt.handle(), &self.api);
                        let api = self.api.clone();
                        self.rt.block_on(async move { api.logout().await });
                        self.show_settings = false;
                        self.home = None;
                        self.playlists.clear();
                    }
                });
            self.show_settings = open;
        }

        if let Some(pid) = self.sync_prompt_pl_id {
            let mut open = true;
            egui::Window::new("Токен Яндекс Музыки для синхронизации")
                .open(&mut open)
                .collapsible(false)
                .resizable(false)
                .anchor(egui::Align2::CENTER_CENTER, Vec2::ZERO)
                .show(ctx, |ui| {
                    ui.set_min_width(360.0);
                    ui.label(
                        RichText::new("Передаётся по HTTPS только в память сервера на время обновления — на диске не сохраняется.")
                            .size(12.0)
                            .color(TEXT_SECONDARY),
                    );
                    ui.add(
                        TextEdit::singleline(&mut self.sync_ym_token)
                            .password(true)
                            .hint_text("OAuth-токен y0_...")
                            .desired_width(340.0),
                    );
                    ui.add_space(8.0);
                    ui.horizontal(|ui| {
                        if ui.button("Отмена").clicked() {
                            self.sync_ym_token.clear();
                            self.sync_prompt_pl_id = None;
                        }
                        if ui
                            .add(egui::Button::new(RichText::new("Синхронизировать").color(Color32::WHITE)).fill(BRAND_CORAL))
                            .clicked()
                        {
                            let tok = self.sync_ym_token.trim().to_string();
                            if !tok.is_empty() {
                                self.trigger_sync_playlist(pid, Some(tok), ctx);
                            }
                        }
                    });
                });
            if !open {
                self.sync_ym_token.clear();
                self.sync_prompt_pl_id = None;
            }
        }

        if self.show_import {
            let mut open = self.show_import;
            egui::Window::new("Импорт плейлиста")
                .open(&mut open)
                .collapsible(false)
                .resizable(false)
                .anchor(egui::Align2::CENTER_CENTER, Vec2::ZERO)
                .show(ctx, |ui| {
                    ui.set_min_width(430.0);
                    ui.horizontal(|ui| {
                        for (t, lbl) in [
                            (ImportTab::LinkOrCode, "Ссылка / Код"),
                            (ImportTab::YandexOAuth, "Яндекс OAuth"),
                            (ImportTab::FileOrText, "Файл / Текст"),
                        ] {
                            let sel = self.import_tab == t;
                            if ui
                                .add(
                                    egui::Button::new(RichText::new(lbl).color(if sel { Color32::WHITE } else { TEXT_SECONDARY }))
                                        .fill(if sel { BRAND_CORAL } else { BG_CARD_HOVER })
                                        .rounding(Rounding::same(8.0)),
                                )
                                .clicked()
                            {
                                self.import_tab = t;
                                self.import_err = None;
                            }
                        }
                    });
                    ui.add_space(8.0);

                    match self.import_tab {
                        ImportTab::LinkOrCode => {
                            ui.label(RichText::new("Ссылка (Яндекс, VK, Spotify, YouTube, SoundCloud, Google Таблицы) или код плейлиста").size(12.0).color(TEXT_SECONDARY));
                            ui.add(TextEdit::singleline(&mut self.import_url).hint_text("https://... или код").desired_width(410.0));
                            ui.add_space(4.0);
                            ui.add(TextEdit::singleline(&mut self.import_title).hint_text("Название (необязательно)").desired_width(410.0));
                        }
                        ImportTab::YandexOAuth => {
                            ui.label(RichText::new("Локальный OAuth-токен (нигде не сохраняется, уходит по HTTPS только в память на момент парсинга)").size(12.0).color(BRAND_MINT));
                            ui.add(TextEdit::singleline(&mut self.import_ym_token).password(true).hint_text("y0_...").desired_width(410.0));
                            ui.checkbox(&mut self.import_ym_likes, "Загрузить мой раздел «Мне нравится»");
                            if !self.import_ym_likes {
                                ui.add(TextEdit::singleline(&mut self.import_url).hint_text("Ссылка на закрытый плейлист Яндекса").desired_width(410.0));
                            }
                        }
                        ImportTab::FileOrText => {
                            ui.label(RichText::new("Перетащи файл (.txt, .csv, .xlsx, .xls, .ods, .m3u) прямо в окно или укажи путь:").size(12.0).color(TEXT_SECONDARY));
                            ui.add(TextEdit::singleline(&mut self.import_file_path).hint_text(r"C:\Users\...\playlist.xlsx").desired_width(410.0));
                            ui.add_space(6.0);
                            ui.label(RichText::new("Или вставь список строками («Артист - Название»):").size(12.0).color(TEXT_SECONDARY));
                            ui.add(TextEdit::multiline(&mut self.import_text).desired_rows(5).desired_width(410.0));
                            ui.add_space(4.0);
                            ui.add(TextEdit::singleline(&mut self.import_title).hint_text("Название плейлиста (необязательно)").desired_width(410.0));
                        }
                    }

                    if let Some(ref err) = self.import_err {
                        ui.add_space(6.0);
                        ui.label(RichText::new(err).size(12.5).color(HEART_RED));
                    }
                    ui.add_space(10.0);
                    ui.horizontal(|ui| {
                        let btn_lbl = if self.import_busy { "Импортирую..." } else { "Добавить в медиатеку" };
                        if ui
                            .add_enabled(
                                !self.import_busy,
                                egui::Button::new(RichText::new(btn_lbl).strong().color(Color32::WHITE))
                                    .fill(BRAND_CORAL)
                                    .rounding(Rounding::same(10.0)),
                            )
                            .clicked()
                        {
                            self.submit_import(ctx);
                        }
                    });
                });
            self.show_import = open;
        }

        if let Some(target) = self.share_modal.clone() {
            let mut open = true;
            egui::Window::new("Поделиться с другом")
                .open(&mut open)
                .collapsible(false)
                .resizable(false)
                .anchor(egui::Align2::CENTER_CENTER, Vec2::ZERO)
                .show(ctx, |ui| {
                    ui.set_min_width(380.0);
                    match &target {
                        ShareModalTarget::Track(tr) => {
                            ui.label(RichText::new(format!("{} — {}", tr.artist, tr.title)).size(14.0).strong());
                        }
                        ShareModalTarget::Playlist(pl) => {
                            ui.label(RichText::new(format!("{} ({} треков)", pl.title, pl.total_count)).size(14.0).strong());
                            if !self.share_code.is_empty() {
                                ui.horizontal(|ui| {
                                    ui.label(RichText::new(format!("Код: {}", self.share_code)).size(12.5).color(BRAND_MINT));
                                    if ui.small_button("Копировать").clicked() {
                                        ctx.copy_text(self.share_code.clone());
                                        self.show_toast("Код скопирован");
                                    }
                                });
                            }
                        }
                    }
                    ui.add_space(6.0);
                    ui.add(TextEdit::singleline(&mut self.share_note).hint_text("Короткая записка (необязательно)").desired_width(360.0));
                    ui.add_space(4.0);
                    ui.add(TextEdit::singleline(&mut self.share_filter).hint_text("Поиск друга").desired_width(360.0));
                    ui.add_space(8.0);
                    if self.share_users_loading {
                        ui.spinner();
                    } else {
                        let q = self.share_filter.trim().to_lowercase();
                        ScrollArea::vertical().max_height(220.0).show(ui, |ui| {
                            for u in self.share_users.clone() {
                                if !q.is_empty() && !u.display_name.to_lowercase().contains(&q) {
                                    continue;
                                }
                                if ui
                                    .add_enabled(
                                        !self.share_busy,
                                        egui::Button::new(RichText::new(format!("✉  {}", u.display_name)).color(TEXT_PRIMARY))
                                            .min_size(Vec2::new(350.0, 34.0))
                                            .fill(BG_CARD_HOVER)
                                            .rounding(Rounding::same(8.0)),
                                    )
                                    .clicked()
                                {
                                    self.send_share(target.clone(), u, ctx);
                                }
                                ui.add_space(4.0);
                            }
                        });
                    }
                });
            if !open {
                self.share_modal = None;
            }
        }

        if self.show_inbox {
            let mut open = self.show_inbox;
            egui::Window::new("Входящие от друзей")
                .open(&mut open)
                .collapsible(false)
                .resizable(false)
                .anchor(egui::Align2::CENTER_CENTER, Vec2::ZERO)
                .show(ctx, |ui| {
                    ui.set_min_width(430.0);
                    if self.inbox_loading && self.inbox_items.is_empty() {
                        ui.spinner();
                    } else if self.inbox_items.is_empty() {
                        ui.label(RichText::new("Пока пусто — когда друг поделится треком или плейлистом, он появится здесь.").size(13.0).color(TEXT_SECONDARY));
                    } else {
                        ScrollArea::vertical().max_height(360.0).show(ui, |ui| {
                            for item in self.inbox_items.clone() {
                                Frame::none()
                                    .fill(BG_CARD_HOVER)
                                    .rounding(Rounding::same(12.0))
                                    .inner_margin(Margin::same(10.0))
                                    .show(ui, |ui| {
                                        ui.horizontal(|ui| {
                                            ui.label(RichText::new(&item.sender_name).size(12.0).strong().color(BRAND_MINT));
                                            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                                                ui.label(RichText::new(if item.kind == "playlist" { "Плейлист" } else { "Трек" }).size(11.0).color(TEXT_SECONDARY));
                                            });
                                        });
                                        ui.label(RichText::new(&item.title).size(14.0).strong());
                                        ui.label(RichText::new(&item.subtitle).size(12.5).color(TEXT_SECONDARY));
                                        if !item.note.is_empty() {
                                            ui.label(RichText::new(format!("«{}»", item.note)).size(12.0).color(TEXT_PRIMARY));
                                        }
                                        ui.add_space(6.0);
                                        ui.horizontal(|ui| {
                                            if let Some(ref tr) = item.track {
                                                if ui
                                                    .add(egui::Button::new(RichText::new("▶ Слушать").color(Color32::WHITE)).fill(BRAND_CORAL))
                                                    .clicked()
                                                {
                                                    self.audio.play(tr.clone(), Some(vec![tr.clone()]), None);
                                                }
                                                if ui
                                                    .add(egui::Button::new("⏭ Далее").fill(BG_CARD))
                                                    .on_hover_text("Поставить следующим в очередь")
                                                    .clicked()
                                                {
                                                    self.queue_play_next(tr.clone());
                                                }
                                            }
                                            let already_acc = self.inbox_accepted.contains(&item.id);
                                            let acc_lbl = if already_acc {
                                                "✓ Добавлено"
                                            } else if item.kind == "playlist" {
                                                "＋ К себе"
                                            } else {
                                                "♥ В Любимые"
                                            };
                                            if ui
                                                .add_enabled(!self.inbox_busy && !already_acc, egui::Button::new(acc_lbl).fill(BG_CARD))
                                                .clicked()
                                            {
                                                self.accept_inbox_item(item.id, ctx);
                                            }
                                            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                                                if ui.add_enabled(!self.inbox_busy, egui::Button::new(RichText::new("✕").color(HEART_RED))).clicked() {
                                                    self.delete_inbox_item(item.id, ctx);
                                                }
                                            });
                                        });
                                    });
                                ui.add_space(6.0);
                            }
                        });
                    }
                });
            self.show_inbox = open;
        }

        if self.show_eq {
            let mut open = self.show_eq;
            let mut eq = self.audio.eq_state();
            egui::Window::new("Эквалайзер")
                .open(&mut open)
                .collapsible(false)
                .resizable(false)
                .anchor(egui::Align2::CENTER_CENTER, Vec2::ZERO)
                .show(ctx, |ui| {
                    ui.set_min_width(420.0);

                    // Header row: master toggle, current preset badge, reset
                    ui.horizontal(|ui| {
                        let toggle_lbl = if eq.enabled { "● Включён" } else { "○ Выключен" };
                        if ui
                            .add(
                                egui::Button::new(
                                    RichText::new(toggle_lbl)
                                        .size(13.0)
                                        .strong()
                                        .color(if eq.enabled { Color32::BLACK } else { TEXT_PRIMARY }),
                                )
                                .fill(if eq.enabled { BRAND_MINT } else { BG_CARD_HOVER })
                                .rounding(Rounding::same(9.0)),
                            )
                            .clicked()
                        {
                            eq.enabled = !eq.enabled;
                            self.audio.set_eq_enabled(eq.enabled);
                        }

                        ui.add_space(6.0);
                        ui.label(
                            RichText::new(format!("Пресет: {}", crate::eq::preset_label(&eq.preset)))
                                .size(12.5)
                                .color(TEXT_SECONDARY),
                        );

                        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                            if ui
                                .add(
                                    egui::Button::new(RichText::new("Сброс").size(12.0).color(TEXT_SECONDARY))
                                        .fill(BG_CARD_HOVER)
                                        .rounding(Rounding::same(8.0)),
                                )
                                .clicked()
                            {
                                self.audio.reset_eq();
                                eq = self.audio.eq_state();
                            }
                        });
                    });

                    ui.add_space(10.0);

                    // Live frequency-response curve visualization
                    let (curve_rect, _) = ui.allocate_exact_size(Vec2::new(420.0, 82.0), Sense::hover());
                    let painter = ui.painter_at(curve_rect);
                    painter.rect_filled(curve_rect, Rounding::same(12.0), BG_CARD);
                    painter.rect_stroke(curve_rect, Rounding::same(12.0), Stroke::new(1.0, BORDER_SUBTLE));
                    let mid_y = curve_rect.center().y;
                    painter.line_segment(
                        [
                            egui::pos2(curve_rect.left() + 8.0, mid_y),
                            egui::pos2(curve_rect.right() - 8.0, mid_y),
                        ],
                        Stroke::new(1.0, Color32::from_rgba_premultiplied(255, 255, 255, 28)),
                    );

                    let samples = 64usize;
                    let f_min = 32.0_f64.ln();
                    let f_max = 18000.0_f64.ln();
                    let mut pts = Vec::with_capacity(samples);
                    let active_bands = if eq.enabled { eq.bands } else { [0.0; 5] };
                    for s in 0..samples {
                        let t = s as f64 / (samples - 1) as f64;
                        let freq = (f_min + t * (f_max - f_min)).exp();
                        let db = crate::eq::frequency_response_db(&active_bands, freq, 44100.0);
                        let x = curve_rect.left() + 10.0 + (curve_rect.width() - 20.0) * (t as f32);
                        let norm = (db / crate::eq::EQ_MAX_DB).clamp(-1.0, 1.0);
                        let y = mid_y - norm * (curve_rect.height() * 0.40);
                        pts.push(egui::pos2(x, y));
                    }
                    let curve_col = if eq.enabled { BRAND_MINT } else { TEXT_SECONDARY };
                    painter.add(egui::Shape::line(pts, Stroke::new(2.2, curve_col)));

                    // Highlight band anchor dots
                    for (idx, &freq) in crate::eq::EQ_FREQS.iter().enumerate() {
                        let t = ((freq.ln() - f_min) / (f_max - f_min)).clamp(0.0, 1.0) as f32;
                        let db = crate::eq::frequency_response_db(&active_bands, freq, 44100.0);
                        let x = curve_rect.left() + 10.0 + (curve_rect.width() - 20.0) * t;
                        let y = mid_y - (db / crate::eq::EQ_MAX_DB).clamp(-1.0, 1.0) * (curve_rect.height() * 0.40);
                        painter.circle_filled(
                            egui::pos2(x, y),
                            3.5,
                            if eq.enabled && eq.bands[idx].abs() > 0.05 { BRAND_CORAL } else { curve_col },
                        );
                    }

                    ui.add_space(10.0);

                    // Preset pills
                    ui.horizontal_wrapped(|ui| {
                        for preset in crate::eq::EQ_PRESETS {
                            let selected = eq.enabled && eq.preset == preset.id;
                            if ui
                                .add(
                                    egui::Button::new(
                                        RichText::new(preset.label)
                                            .size(12.0)
                                            .color(if selected { Color32::WHITE } else { TEXT_SECONDARY }),
                                    )
                                    .fill(if selected { BRAND_CORAL } else { BG_CARD_HOVER })
                                    .rounding(Rounding::same(8.0)),
                                )
                                .clicked()
                            {
                                self.audio.apply_eq_preset(preset.id);
                                eq = self.audio.eq_state();
                            }
                        }
                    });

                    ui.add_space(12.0);

                    // 5 vertical band sliders
                    ui.columns(crate::eq::EQ_BANDS, |cols| {
                        for i in 0..crate::eq::EQ_BANDS {
                            cols[i].vertical_centered(|ui| {
                                let mut g = eq.bands[i];
                                let sign = if g > 0.05 { "+" } else { "" };
                                ui.label(
                                    RichText::new(format!("{sign}{g:.1} дБ"))
                                        .size(11.5)
                                        .strong()
                                        .color(if eq.enabled && g.abs() > 0.05 { BRAND_MINT } else { TEXT_SECONDARY }),
                                );
                                ui.add_space(4.0);
                                ui.spacing_mut().slider_width = 128.0;
                                let resp = ui.add(
                                    egui::Slider::new(&mut g, crate::eq::EQ_MIN_DB..=crate::eq::EQ_MAX_DB)
                                        .vertical()
                                        .step_by(0.5)
                                        .show_value(false)
                                        .trailing_fill(true),
                                );
                                if resp.changed() {
                                    self.audio.set_eq_band(i, g);
                                }
                                ui.add_space(4.0);
                                ui.label(
                                    RichText::new(crate::eq::EQ_LABELS[i])
                                        .size(11.5)
                                        .color(TEXT_PRIMARY),
                                );
                            });
                        }
                    });

                    ui.add_space(8.0);
                    ui.label(
                        RichText::new("Мягкий лимитер активен: звук не хрипит даже на +12 дБ")
                            .size(11.0)
                            .color(TEXT_SECONDARY),
                    );
                });
            self.show_eq = open;
        }

        if let Some(choices) = self.artist_picker.clone() {
            let mut open = true;
            egui::Window::new("Выбери артиста")
                .open(&mut open)
                .collapsible(false)
                .resizable(false)
                .anchor(egui::Align2::CENTER_CENTER, Vec2::ZERO)
                .show(ctx, |ui| {
                    ui.set_min_width(240.0);
                    for name in choices {
                        if ui
                            .add(
                                egui::Button::new(RichText::new(&name).size(14.0))
                                    .min_size(Vec2::new(220.0, 34.0))
                                    .fill(BG_CARD_HOVER)
                                    .rounding(Rounding::same(10.0)),
                            )
                            .clicked()
                        {
                            self.artist_picker = None;
                            self.open_detail(
                                DetailView::Artist(ArtistItem {
                                    artist_id: "0".into(),
                                    name,
                                    ..Default::default()
                                }),
                                ctx,
                            );
                        }
                    }
                });
            if !open {
                self.artist_picker = None;
            }
        }
    }
}

impl eframe::App for FreeWaveApp {
    fn update(&mut self, ctx: &Context, _frame: &mut eframe::Frame) {
        self.process_events(ctx);
        self.covers.poll_ready(ctx);

        // Intercept window close (×) to hide into system tray instead of exiting, unless Quit was explicitly requested.
        if ctx.input(|i| i.viewport().close_requested()) {
            self.persist_window_geometry_now();
            if !tray::is_quit_requested() && self.tray_on_close {
                ctx.send_viewport_cmd(egui::ViewportCommand::CancelClose);
                self.hide_to_tray();
                return;
            }
        }

        // Track window size/position changes (debounced) & optionally hide into tray when minimized (—).
        let minimized_now = ctx.input(|i| i.viewport().minimized.unwrap_or(false));
        if minimized_now && !self.in_tray && self.tray_on_minimize && !tray::recently_restored() {
            self.hide_to_tray();
            return;
        }
        if self.in_tray && tray::is_window_visible(self.hwnd_ptr()) && !minimized_now {
            self.in_tray = false;
        }
        self.track_window_geometry(ctx);

        let snap = self.audio.snapshot();
        self.sync_smtc(&snap);

        // Global keyboard shortcuts when no text input is focused
        if !ctx.wants_keyboard_input() && self.api.is_authenticated() {
            ctx.input(|i| {
                if i.key_pressed(egui::Key::Space) {
                    self.audio.toggle_play_pause();
                } else if i.modifiers.ctrl && i.key_pressed(egui::Key::ArrowRight) {
                    self.audio.next_track();
                } else if i.modifiers.ctrl && i.key_pressed(egui::Key::ArrowLeft) {
                    self.audio.previous_track();
                }
            });
        }

        if !self.api.is_authenticated() {
            self.draw_login(ctx);
            return;
        }

        self.draw_sidebar(ctx);
        self.draw_player_bar(ctx, &snap);

        let pad_x = if ctx.screen_rect().width() < 820.0 { 14.0 } else { 24.0 };
        egui::CentralPanel::default()
            .frame(Frame::none().fill(BG_BASE).inner_margin(Margin::symmetric(pad_x, 16.0)))
            .show(ctx, |ui| {
                if let Some((ref title, done, total)) = self.batch_progress {
                    Frame::none()
                        .fill(Color32::from_rgba_premultiplied(61, 240, 194, 24))
                        .rounding(Rounding::same(10.0))
                        .inner_margin(Margin::symmetric(12.0, 6.0))
                        .show(ui, |ui| {
                            ui.label(
                                RichText::new(format!("Скачиваю «{title}»: {done}/{total}"))
                                    .size(12.5)
                                    .color(BRAND_MINT),
                            );
                        });
                    ui.add_space(10.0);
                }

                if self.expanded_player {
                    self.draw_expanded_player(ui, ctx, &snap);
                } else {
                    let scroll_id = if self.detail.is_some() {
                        format!("scroll_detail_{}", self.detail_gen)
                    } else {
                        format!("scroll_tab_{:?}", self.tab)
                    };
                    ScrollArea::vertical()
                        .id_salt(scroll_id)
                        .auto_shrink([false, false])
                        .show(ui, |ui| {
                        if let Some(view) = self.detail.clone() {
                            self.draw_detail(ui, ctx, view, &snap);
                        } else {
                            match self.tab {
                                TabId::Home => self.draw_home(ui, ctx, &snap),
                                TabId::Library => self.draw_library(ui, ctx),
                                TabId::Offline => self.draw_offline(ui, ctx, &snap),
                                TabId::Search => self.draw_search(ui, ctx, &snap),
                            }
                        }
                        ui.add_space(16.0);
                    });
                }
            });

        // Drag-and-drop playlist file (.txt/.csv/.xlsx/.xls/.ods/.m3u) directly into FreeWave window
        let dropped_paths: Vec<std::path::PathBuf> = ctx.input(|i| {
            i.raw
                .dropped_files
                .iter()
                .filter_map(|f| f.path.clone())
                .collect()
        });
        if let Some(first_path) = dropped_paths.first() {
            self.import_file_path = first_path.to_string_lossy().to_string();
            self.import_tab = ImportTab::FileOrText;
            self.import_err = None;
            self.show_import = true;
        }

        self.draw_modals(ctx, &snap);

        // Floating toast banner
        if let Some((ref msg, _)) = self.toast {
            egui::Area::new(egui::Id::new("hm_toast"))
                .anchor(egui::Align2::CENTER_TOP, Vec2::new(0.0, 14.0))
                .interactable(false)
                .show(ctx, |ui| {
                    Frame::none()
                        .fill(Color32::from_rgba_premultiplied(24, 27, 42, 245))
                        .stroke(Stroke::new(1.0_f32, BRAND_MINT))
                        .rounding(Rounding::same(20.0))
                        .inner_margin(Margin::symmetric(16.0, 8.0))
                        .show(ui, |ui| {
                            ui.label(RichText::new(msg).size(13.0).strong().color(TEXT_PRIMARY));
                        });
                });
        }

        // ZERO-GPU IN BACKGROUND: only tick 4Hz progress bar when playing AND window is focused & not minimized!
        let focused = ctx.input(|i| i.focused);
        let minimized = ctx.input(|i| i.viewport().minimized.unwrap_or(false));
        if !minimized && !self.in_tray && focused && (snap.is_playing || snap.is_buffering || self.toast.is_some() || self.geom_save_at.is_some() || self.search_debounce_at.is_some() || self.batch_like_busy || self.import_busy || self.sync_busy || self.share_busy || self.inbox_loading || self.inbox_busy || self.share_users_loading) {
            ctx.request_repaint_after(Duration::from_millis(250));
        } else if !minimized && !self.in_tray && !self.online && self.api.is_authenticated() {
            ctx.request_repaint_after(Duration::from_secs(2));
        }
    }

    fn on_exit(&mut self, _gl: Option<&eframe::glow::Context>) {
        self.persist_window_geometry_now();
        self.audio.stop();
        self.connect.stop(self.rt.handle(), &self.api);
    }
}

impl FreeWaveApp {
    fn open_share_modal(&mut self, target: ShareModalTarget, ctx: &Context) {
        self.share_note.clear();
        self.share_filter.clear();
        self.share_code.clear();
        if let ShareModalTarget::Playlist(ref pl) = target {
            if !pl.share_code.is_empty() {
                self.share_code = pl.share_code.clone();
            } else if pl.id > 0 {
                let api = self.api.clone();
                let tx = self.ev_tx.clone();
                let ctx_c = ctx.clone();
                let pid = pl.id;
                self.rt.spawn(async move {
                    if let Ok(r) = api.ensure_share_code(pid).await {
                        if !r.share_code.is_empty() {
                            let _ = tx.send(AppEvent::ShareCodeLoaded(pid, r.share_code));
                            ctx_c.request_repaint();
                        }
                    }
                });
            }
        }
        self.share_modal = Some(target);
        self.share_users_loading = true;
        let api = self.api.clone();
        let tx = self.ev_tx.clone();
        let ctx_c = ctx.clone();
        self.rt.spawn(async move {
            let res = api.fetch_share_users().await.map(|r| r.users);
            let _ = tx.send(AppEvent::ShareUsersLoaded(res));
            ctx_c.request_repaint();
        });
    }

    fn send_share(&mut self, target: ShareModalTarget, user: ShareableUser, ctx: &Context) {
        if self.share_busy {
            return;
        }
        self.share_busy = true;
        let api = self.api.clone();
        let tx = self.ev_tx.clone();
        let ctx_c = ctx.clone();
        let note = self.share_note.trim().to_string();
        let who = user.display_name.clone();
        self.rt.spawn(async move {
            let res = match target {
                ShareModalTarget::Track(tr) => api.share_track(&tr, user.user_id, &note).await.map(|_| who),
                ShareModalTarget::Playlist(pl) => api.share_playlist(pl.id, user.user_id, &note).await.map(|_| who),
            };
            let _ = tx.send(AppEvent::ShareSent(res));
            ctx_c.request_repaint();
        });
    }

    fn trigger_sync_playlist(&mut self, pid: i64, yandex_token: Option<String>, ctx: &Context) {
        if self.sync_busy {
            return;
        }
        self.sync_busy = true;
        let api = self.api.clone();
        let tx = self.ev_tx.clone();
        let ctx_c = ctx.clone();
        self.rt.spawn(async move {
            let res = api.sync_playlist(pid, yandex_token.as_deref()).await;
            let _ = tx.send(AppEvent::SyncPlaylistDone(pid, res));
            ctx_c.request_repaint();
        });
    }

    fn submit_import(&mut self, ctx: &Context) {
        if self.import_busy {
            return;
        }
        self.import_err = None;
        let title_opt = self.import_title.trim().to_string();
        let url = self.import_url.trim().to_string();
        let tok = self.import_ym_token.trim().to_string();
        let ym_likes = self.import_ym_likes;
        let txt = self.import_text.trim().to_string();
        let fpath = self.import_file_path.trim().trim_matches('"').to_string();

        let (req_url, req_tok, req_likes, req_text, req_fname, req_bytes) = match self.import_tab {
            ImportTab::LinkOrCode => {
                if url.is_empty() {
                    self.import_err = Some("Вставь ссылку или код плейлиста".into());
                    return;
                }
                (Some(url), None, false, None, None, None)
            }
            ImportTab::YandexOAuth => {
                if tok.is_empty() {
                    self.import_err = Some("Вставь OAuth-токен Яндекс Музыки".into());
                    return;
                }
                if !ym_likes && url.is_empty() {
                    self.import_err = Some("Укажи ссылку на закрытый плейлист или включи «Мне нравится»".into());
                    return;
                }
                (if ym_likes { None } else { Some(url) }, Some(tok), ym_likes, None, None, None)
            }
            ImportTab::FileOrText => {
                if !fpath.is_empty() {
                    let path = std::path::Path::new(&fpath);
                    match std::fs::read(path) {
                        Ok(bytes) => {
                            let fname = path.file_name().and_then(|n| n.to_str()).unwrap_or("import.txt").to_string();
                            (None, None, false, None, Some(fname), Some(bytes))
                        }
                        Err(e) => {
                            self.import_err = Some(format!("Не удалось прочитать файл: {e}"));
                            return;
                        }
                    }
                } else if !txt.is_empty() {
                    (None, None, false, Some(txt), None, None)
                } else {
                    self.import_err = Some("Укажи файл или вставь список треков".into());
                    return;
                }
            }
        };

        self.import_busy = true;
        let api = self.api.clone();
        let tx = self.ev_tx.clone();
        let ctx_c = ctx.clone();
        self.rt.spawn(async move {
            let res = api
                .import_playlist(
                    req_url.as_deref(),
                    req_tok.as_deref(),
                    req_likes,
                    if title_opt.is_empty() { None } else { Some(title_opt.as_str()) },
                    req_text.as_deref(),
                    req_fname.as_deref(),
                    req_bytes.as_deref(),
                )
                .await;
            let _ = tx.send(AppEvent::ImportPlaylistDone(res));
            ctx_c.request_repaint();
        });
    }

    fn load_inbox(&mut self, ctx: &Context) {
        self.inbox_loading = true;
        let api = self.api.clone();
        let tx = self.ev_tx.clone();
        let ctx_c = ctx.clone();
        self.rt.spawn(async move {
            let res = api.fetch_inbox().await;
            if res.is_ok() {
                let _ = api.mark_inbox_seen().await;
            }
            let _ = tx.send(AppEvent::InboxLoaded(res));
            ctx_c.request_repaint();
        });
    }

    fn accept_inbox_item(&mut self, item_id: i64, ctx: &Context) {
        if self.inbox_busy {
            return;
        }
        self.inbox_busy = true;
        let api = self.api.clone();
        let tx = self.ev_tx.clone();
        let ctx_c = ctx.clone();
        self.rt.spawn(async move {
            let res = api.accept_inbox_item(item_id).await.map(|r| {
                let msg = if r.kind == "playlist" {
                    "Плейлист добавлен в медиатеку".into()
                } else {
                    "Трек добавлен в Любимые".into()
                };
                (msg, true, Some(item_id))
            });
            let _ = tx.send(AppEvent::InboxActionDone(res));
            ctx_c.request_repaint();
        });
    }

    fn delete_inbox_item(&mut self, item_id: i64, ctx: &Context) {
        if self.inbox_busy {
            return;
        }
        self.inbox_busy = true;
        let api = self.api.clone();
        let tx = self.ev_tx.clone();
        let ctx_c = ctx.clone();
        self.rt.spawn(async move {
            let res = api.delete_inbox_item(item_id).await.map(|_| ("Удалено из входящих".into(), false, None));
            let _ = tx.send(AppEvent::InboxActionDone(res));
            ctx_c.request_repaint();
        });
    }
}

fn apply_theme(ctx: &Context) {
    let mut visuals = egui::Visuals::dark();
    visuals.panel_fill = BG_BASE;
    visuals.window_fill = BG_CARD;
    visuals.extreme_bg_color = Color32::from_rgb(13, 14, 21);
    visuals.faint_bg_color = Color32::from_rgb(20, 22, 33);
    visuals.widgets.inactive.bg_fill = Color32::from_rgb(28, 31, 46);
    visuals.widgets.hovered.bg_fill = Color32::from_rgb(38, 42, 62);
    visuals.widgets.active.bg_fill = BRAND_CORAL;
    visuals.selection.bg_fill = BRAND_CORAL;
    visuals.window_rounding = Rounding::same(16.0);
    ctx.set_visuals(visuals);

    // Load native Windows Segoe UI font for crisp Russian typography
    let mut fonts = egui::FontDefinitions::default();
    let candidates = [
        ("segoe_ui", r"C:\Windows\Fonts\segoeui.ttf"),
        ("segoe_sym", r"C:\Windows\Fonts\seguisym.ttf"),
    ];
    for (name, path) in candidates {
        if let Ok(bytes) = std::fs::read(path) {
            fonts
                .font_data
                .insert(name.to_string(), egui::FontData::from_owned(bytes));
            if let Some(fam) = fonts.families.get_mut(&egui::FontFamily::Proportional) {
                if name == "segoe_ui" {
                    fam.insert(0, name.to_string());
                } else {
                    fam.push(name.to_string());
                }
            }
        }
    }
    ctx.set_fonts(fonts);
}

fn extract_hwnd(cc: &eframe::CreationContext<'_>) -> Option<*mut std::ffi::c_void> {
    use raw_window_handle::{HasWindowHandle, RawWindowHandle};
    let handle = cc.window_handle().ok()?;
    match handle.as_raw() {
        RawWindowHandle::Win32(w) => {
            let hwnd = w.hwnd.get() as *mut std::ffi::c_void;
            // Apply Windows 11 dark titlebar automatically
            #[cfg(windows)]
            unsafe {
                let dark: i32 = 1;
                let _ = windows_sys::Win32::Graphics::Dwm::DwmSetWindowAttribute(
                    hwnd,
                    20, // DWMWA_USE_IMMERSIVE_DARK_MODE
                    &dark as *const _ as *const _,
                    4,
                );
            }
            Some(hwnd)
        }
        _ => None,
    }
}

fn open_url(url: &str) {
    #[cfg(target_os = "windows")]
    {
        let _ = std::process::Command::new("cmd")
            .args(["/C", "start", "", url])
            .spawn();
    }
}

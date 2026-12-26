use base64::Engine as _;
use crate::models::*;
use crate::storage::LocalStorage;
use reqwest::Client;
use serde::de::DeserializeOwned;
use serde_json::json;
use std::sync::{Arc, RwLock};
use std::time::Duration;

pub const EMBEDDED_API_URL: Option<&str> = match option_env!("FREEWAVE_API_URL") {
    Some(v) if !v.is_empty() => Some(v),
    _ => None,
};

#[derive(Clone)]
pub struct ApiClient {
    api_base: Arc<RwLock<String>>,
    pub http: Client,
    pub connect_http: Client,
    pub storage: LocalStorage,
    session: Arc<RwLock<SessionData>>,
}

impl ApiClient {
    pub fn normalize_server_url(raw: &str) -> String {
        let mut s = raw.trim().trim_end_matches('/').to_string();
        if s.is_empty() {
            return s;
        }
        let low = s.to_lowercase();
        if !low.starts_with("http://") && !low.starts_with("https://") {
            let is_local = low.starts_with("localhost")
                || low.starts_with("127.")
                || low.starts_with("10.")
                || low.starts_with("192.168.")
                || low.starts_with("100.");
            s = format!("{}{}", if is_local { "http://" } else { "https://" }, s);
        }
        s
    }

    pub fn new(storage: LocalStorage) -> Self {
        let saved_url = Self::normalize_server_url(&storage.load_settings().server_url);
        let embedded_url = Self::normalize_server_url(EMBEDDED_API_URL.unwrap_or(""));
        let api_base = if saved_url.is_empty() { embedded_url } else { saved_url };
        let http = Client::builder()
            .no_proxy()
            .connect_timeout(Duration::from_secs(8))
            .tcp_keepalive(Some(Duration::from_secs(20)))
            .pool_max_idle_per_host(6)
            .build()
            .unwrap_or_else(|_| Client::new());
        // Dedicated HTTP pool for FreeWave Connect so slow audio downloads never starve poll/heartbeat sockets
        let connect_http = Client::builder()
            .no_proxy()
            .connect_timeout(Duration::from_secs(8))
            .tcp_keepalive(Some(Duration::from_secs(20)))
            .pool_max_idle_per_host(4)
            .build()
            .unwrap_or_else(|_| Client::new());
        let initial = storage.load_session();
        Self {
            api_base: Arc::new(RwLock::new(api_base)),
            http,
            connect_http,
            storage,
            session: Arc::new(RwLock::new(initial)),
        }
    }

    pub fn api_base(&self) -> String {
        self.api_base.read().map(|g| g.clone()).unwrap_or_default()
    }

    pub fn set_api_base(&self, raw: &str) -> String {
        let norm = Self::normalize_server_url(raw);
        let effective = if norm.is_empty() {
            Self::normalize_server_url(EMBEDDED_API_URL.unwrap_or(""))
        } else {
            norm.clone()
        };
        if let Ok(mut g) = self.api_base.write() {
            *g = effective.clone();
        }
        let mut st = self.storage.load_settings();
        st.server_url = norm;
        self.storage.save_settings(&st);
        effective
    }

    pub async fn fetch_public_info(&self, raw_url: &str) -> Result<(String, PublicInfoResponse), String> {
        let norm = Self::normalize_server_url(raw_url);
        if norm.is_empty() {
            return Err("Укажи адрес сервера (https://...)".into());
        }
        let url = format!("{norm}/api/app/public_info");
        let resp = self
            .http
            .get(&url)
            .timeout(Duration::from_secs(10))
            .send()
            .await
            .map_err(|_| "Сервер не отвечает — проверь адрес и порт".to_string())?;
        if !resp.status().is_success() {
            return Err(format!("Сервер вернул ошибку ({})", resp.status().as_u16()));
        }
        let info = resp
            .json::<PublicInfoResponse>()
            .await
            .map_err(|_| "Некорректный ответ сервера".to_string())?;
        if !info.ok {
            return Err("Это не сервер FreeWave".into());
        }
        let saved = self.set_api_base(&norm);
        Ok((saved, info))
    }

    pub fn is_configured(&self) -> bool {
        !self.api_base().is_empty()
    }

    pub fn session(&self) -> SessionData {
        self.session.read().map(|g| g.clone()).unwrap_or_default()
    }

    pub fn is_authenticated(&self) -> bool {
        !self.session().token.is_empty()
    }

    pub fn set_session(&self, sess: SessionData) {
        self.storage.save_session(&sess);
        if let Ok(mut g) = self.session.write() {
            *g = sess;
        }
    }

    pub fn clear_session(&self) {
        self.storage.clear_session();
        if let Ok(mut g) = self.session.write() {
            *g = SessionData::default();
        }
    }

    pub fn full_url(&self, path_or_url: &str) -> String {
        if path_or_url.starts_with("http://") || path_or_url.starts_with("https://") {
            return path_or_url.to_string();
        }
        let clean = if path_or_url.starts_with('/') {
            path_or_url.to_string()
        } else {
            format!("/{path_or_url}")
        };
        format!("{}{}", self.api_base(), clean)
    }

    async fn get_json<T: DeserializeOwned>(&self, path: &str, timeout_secs: u64) -> Result<T, String> {
        if self.api_base().is_empty() {
            return Err("API URL не настроен".into());
        }
        let token = self.session().token;
        let url = self.full_url(path);
        for attempt in 0..2 {
            let mut req = self.http.get(&url).timeout(Duration::from_secs(timeout_secs));
            if !token.is_empty() {
                req = req.bearer_auth(&token);
            }
            match req.send().await {
                Ok(resp) => {
                    let status = resp.status();
                    if status.as_u16() == 401 {
                        let body = resp.text().await.unwrap_or_default().to_lowercase();
                        if body.contains("unauthorized") {
                            self.clear_session();
                        }
                        return Err("Сессия истекла — войди снова".into());
                    }
                    if !status.is_success() {
                        let txt = resp.text().await.unwrap_or_default();
                        if status.as_u16() >= 400 && status.as_u16() < 500 {
                            if let Ok(v) = serde_json::from_str::<serde_json::Value>(&txt) {
                                if let Some(msg) = v.get("error").and_then(|e| e.as_str()).filter(|s| !s.trim().is_empty()) {
                                    return Err(msg.trim().to_string());
                                }
                            }
                        }
                        return Err(format!("Ошибка сервера ({})", status.as_u16()));
                    }
                    return resp.json::<T>().await.map_err(|e| format!("Ошибка ответа: {e}"));
                }
                Err(_) if attempt == 0 => {
                    tokio::time::sleep(Duration::from_millis(400)).await;
                }
                Err(_) => {
                    return Err("Нет связи с медиатекой".into());
                }
            }
        }
        Err("Нет связи с медиатекой".into())
    }

    async fn post_json<T: DeserializeOwned>(
        &self,
        path: &str,
        body: &serde_json::Value,
        include_auth: bool,
        timeout_secs: u64,
    ) -> Result<T, String> {
        if self.api_base().is_empty() {
            return Err("API URL не настроен".into());
        }
        let url = self.full_url(path);
        let mut req = self
            .http
            .post(&url)
            .timeout(Duration::from_secs(timeout_secs))
            .json(body);
        if include_auth {
            let token = self.session().token;
            if !token.is_empty() {
                req = req.bearer_auth(&token);
            }
        }
        let resp = req.send().await.map_err(|_| "Нет связи с медиатекой".to_string())?;
        let status = resp.status();
        if status.as_u16() == 401 {
            let txt = resp.text().await.unwrap_or_default().to_lowercase();
            if include_auth && txt.contains("unauthorized") {
                self.clear_session();
            }
            return Err("Неверный или просроченный код".into());
        }
        if status.as_u16() == 429 {
            return Err("Слишком много попыток — подожди немного".into());
        }
        if !status.is_success() {
            let txt = resp.text().await.unwrap_or_default();
            if status.as_u16() >= 400 && status.as_u16() < 500 {
                if let Ok(v) = serde_json::from_str::<serde_json::Value>(&txt) {
                    if let Some(msg) = v.get("error").and_then(|e| e.as_str()).filter(|s| !s.trim().is_empty()) {
                        return Err(msg.trim().to_string());
                    }
                }
            }
            return Err(format!("Ошибка сервера ({})", status.as_u16()));
        }
        resp.json::<T>().await.map_err(|e| format!("Ошибка ответа: {e}"))
    }

    pub async fn exchange_code(&self, code: &str, device_name: &str) -> Result<SessionData, String> {
        let res: AuthExchangeResponse = self
            .post_json(
                "/api/app/auth/exchange",
                &json!({ "code": code.trim(), "device_name": device_name }),
                false,
                15,
            )
            .await?;
        if res.token.is_empty() {
            return Err("Неверный код входа".into());
        }
        let clean_name = res.user.name.trim();
        let raw_h = res.user.username.trim();
        let handle = if raw_h.is_empty() {
            String::new()
        } else if raw_h.starts_with('@') {
            raw_h.to_string()
        } else {
            format!("@{raw_h}")
        };
        let sess = SessionData {
            token: res.token,
            user_name: if clean_name.is_empty() { "Слушатель".into() } else { clean_name.into() },
            user_handle: handle,
        };
        self.set_session(sess.clone());
        Ok(sess)
    }

    pub async fn fetch_me(&self) -> Result<MeResponse, String> {
        let me: MeResponse = self.get_json("/api/app/me", 12).await?;
        let mut s = self.session();
        if !me.user.name.trim().is_empty() {
            s.user_name = me.user.name.trim().to_string();
        }
        let rh = me.user.username.trim();
        if !rh.is_empty() {
            s.user_handle = if rh.starts_with('@') { rh.to_string() } else { format!("@{rh}") };
        }
        if !s.token.is_empty() {
            self.set_session(s);
        }
        Ok(me)
    }

    pub async fn logout(&self) {
        let _ = self
            .post_json::<serde_json::Value>("/api/app/auth/logout", &json!({}), true, 6)
            .await;
        self.clear_session();
    }

    pub async fn fetch_home(&self) -> Result<HomePayload, String> {
        let h: HomePayload = self.get_json("/api/app/home", 20).await?;
        self.storage.save_home_cache(&h);
        if !h.playlists.is_empty() {
            self.storage.save_playlists_cache(&h.playlists);
        }
        Ok(h)
    }

    pub async fn fetch_playlists(&self) -> Result<Vec<PlaylistSummary>, String> {
        let r: PlaylistsResponse = self.get_json("/api/app/playlists", 15).await?;
        self.storage.save_playlists_cache(&r.playlists);
        Ok(r.playlists)
    }

    pub async fn fetch_all_favorites(&self) -> Result<Vec<Track>, String> {
        let mut all = Vec::new();
        let mut offset = 0usize;
        let limit = 200usize;
        loop {
            let r: FavoritesResponse = self
                .get_json(&format!("/api/app/favorites?offset={offset}&limit={limit}"), 20)
                .await?;
            let got = r.tracks.len();
            all.extend(r.tracks);
            if got < limit || (r.total > 0 && all.len() >= r.total) {
                break;
            }
            offset += limit;
        }
        self.storage.save_playlist_tracks_cache(0, true, &all);
        Ok(all)
    }

    pub async fn fetch_all_playlist_tracks(&self, playlist_id: i64) -> Result<(PlaylistSummary, Vec<Track>), String> {
        let mut all = Vec::new();
        let mut offset = 0usize;
        let limit = 200usize;
        let mut meta: Option<PlaylistSummary> = None;
        loop {
            let r: PlaylistDetailResponse = self
                .get_json(
                    &format!("/api/app/playlists/{playlist_id}?offset={offset}&limit={limit}"),
                    20,
                )
                .await?;
            let total = r.playlist.total_count;
            meta = Some(r.playlist);
            let got = r.tracks.len();
            all.extend(r.tracks);
            if got < limit || (total > 0 && all.len() >= total) {
                break;
            }
            offset += limit;
        }
        self.storage.save_playlist_tracks_cache(playlist_id, false, &all);
        let summary = meta.unwrap_or_else(|| PlaylistSummary {
            id: playlist_id,
            title: "Плейлист".into(),
            ..Default::default()
        });
        Ok((summary, all))
    }

    pub async fn fetch_releases(&self) -> Result<Vec<ReleaseItem>, String> {
        let r: ReleasesResponse = self.get_json("/api/app/releases", 20).await?;
        Ok(r.releases)
    }

    pub async fn fetch_release_detail(&self, album_id: &str) -> Result<ReleaseDetailResponse, String> {
        self.get_json(&format!("/api/app/releases/{}", urlencoding::encode(album_id)), 20)
            .await
    }

    pub async fn fetch_track_album(&self, track: &Track) -> Result<ReleaseDetailResponse, String> {
        let mut qs = format!(
            "artist={}&title={}",
            urlencoding::encode(&track.artist),
            urlencoding::encode(&track.title)
        );
        if !track.album.is_empty() {
            qs.push_str(&format!("&album={}", urlencoding::encode(&track.album)));
        }
        if !track.catalog_ref.is_empty() {
            qs.push_str(&format!("&catalog_ref={}", urlencoding::encode(&track.catalog_ref)));
        }
        self.get_json(&format!("/api/app/track/album?{qs}"), 20).await
    }

    pub async fn search(&self, query: &str) -> Result<SearchPayload, String> {
        self.get_json(&format!("/api/app/search?q={}", urlencoding::encode(query)), 20)
            .await
    }

    pub async fn fetch_artist_detail(&self, artist_id: &str, name: &str) -> Result<ArtistDetailResponse, String> {
        let aid = if artist_id.trim().is_empty() { "0" } else { artist_id.trim() };
        self.get_json(
            &format!(
                "/api/app/artist/{}?name={}",
                urlencoding::encode(aid),
                urlencoding::encode(name)
            ),
            20,
        )
        .await
    }

    pub async fn next_wave(
        &self,
        mode: &str,
        seed_artist: &str,
        seed_title: &str,
        count: usize,
    ) -> Result<WaveNextResponse, String> {
        let mut body = json!({ "count": count });
        if !mode.is_empty() {
            body["mode"] = json!(mode);
        }
        if !seed_artist.is_empty() {
            body["seed_artist"] = json!(seed_artist);
        }
        if !seed_title.is_empty() {
            body["seed_title"] = json!(seed_title);
        }
        self.post_json("/api/app/wave/next", &body, true, 35).await
    }

    pub async fn toggle_like(&self, track: &Track, liked: bool) -> Result<(), String> {
        let mode = if liked { "like" } else { "unlike" };
        let _: serde_json::Value = self
            .post_json(
                "/api/app/like",
                &json!({
                    "track_id": track.id,
                    "fingerprint": track.fingerprint,
                    "artist": track.artist,
                    "title": track.title,
                    "album": track.album,
                    "duration_s": track.duration_s,
                    "catalog_ref": track.catalog_ref,
                    "cover_url": track.cover_url,
                    "mode": mode,
                    "liked": liked,
                }),
                true,
                12,
            )
            .await?;
        Ok(())
    }

    pub async fn like_all_playlist(&self, playlist_id: i64) -> Result<BatchFavoritesResponse, String> {
        self.post_json(
            &format!("/api/app/playlists/{playlist_id}/like_all"),
            &json!({}),
            true,
            30,
        )
        .await
    }

    pub async fn like_tracks_batch(&self, tracks: &[Track]) -> Result<BatchFavoritesResponse, String> {
        let items: Vec<serde_json::Value> = tracks
            .iter()
            .take(3000)
            .map(|t| {
                json!({
                    "artist": t.artist,
                    "title": t.title,
                    "album": t.album,
                    "duration_s": t.duration_s,
                    "catalog_ref": t.catalog_ref,
                })
            })
            .collect();
        self.post_json(
            "/api/app/favorites/batch",
            &json!({ "tracks": items }),
            true,
            30,
        )
        .await
    }

    pub async fn save_playlist_to_library(
        &self,
        album_id: Option<&str>,
        title: &str,
        source: &str,
        tracks: &[Track],
        mode: &str,
    ) -> Result<SavePlaylistResponse, String> {
        let items: Vec<serde_json::Value> = tracks
            .iter()
            .take(500)
            .map(|t| {
                json!({
                    "artist": t.artist,
                    "title": t.title,
                    "album": t.album,
                    "duration_s": t.duration_s,
                    "catalog_ref": t.catalog_ref,
                    "cover_url": t.cover_url,
                    "cover_proxy_path": t.cover_proxy_path,
                })
            })
            .collect();
        let mut body = json!({
            "title": title,
            "source": source,
            "tracks": items,
            "mode": mode,
        });
        if let Some(aid) = album_id {
            if !aid.is_empty() {
                body["album_id"] = json!(aid);
                body["source_url"] = json!(format!("https://www.deezer.com/album/{aid}"));
            }
        }
        self.post_json("/api/app/playlists/save", &body, true, 25)
            .await
    }

    pub async fn check_health(&self) -> bool {
        if !self.is_authenticated() {
            return false;
        }
        self.get_json::<serde_json::Value>("/api/app/health", 6)
            .await
            .is_ok()
    }

    pub async fn send_dislike(&self, track: &Track) -> Result<(), String> {
        let _: serde_json::Value = self
            .post_json(
                "/api/app/dislike",
                &json!({
                    "track_id": track.id,
                    "fingerprint": track.fingerprint,
                    "artist": track.artist,
                    "title": track.title,
                    "catalog_ref": track.catalog_ref,
                }),
                true,
                12,
            )
            .await?;
        Ok(())
    }

    pub async fn record_play_event(&self, track: &Track) {
        let _ = self
            .post_json::<serde_json::Value>(
                "/api/app/play_event",
                &json!({
                    "track_id": track.id,
                    "fingerprint": track.fingerprint,
                    "artist": track.artist,
                    "title": track.title,
                    "catalog_ref": track.catalog_ref,
                }),
                true,
                10,
            )
            .await;
    }

    pub async fn prefetch_tracks(&self, tracks: &[Track]) {
        if tracks.is_empty() {
            return;
        }
        let items: Vec<serde_json::Value> = tracks
            .iter()
            .take(3)
            .map(|t| {
                json!({
                    "track_id": t.id,
                    "fingerprint": t.fingerprint,
                    "artist": t.artist,
                    "title": t.title,
                    "catalog_ref": t.catalog_ref,
                    "cover_url": t.cover_url,
                    "duration_s": t.duration_s,
                })
            })
            .collect();
        let _ = self
            .post_json::<serde_json::Value>("/api/app/prefetch", &json!({ "tracks": items }), true, 12)
            .await;
    }

    pub async fn fetch_audio_bytes(&self, track: &Track) -> Result<(Vec<u8>, String), String> {
        self.fetch_audio_bytes_opts(track, false).await
    }

    pub async fn fetch_audio_bytes_opts(
        &self,
        track: &Track,
        force_retry: bool,
    ) -> Result<(Vec<u8>, String), String> {
        // Offline fast path first
        let key = track.unique_key();
        if let Some(local) = self.storage.find_local_audio(&key) {
            if let Ok(bytes) = std::fs::read(&local) {
                if bytes.len() > 2048 {
                    let ext = local
                        .extension()
                        .and_then(|s| s.to_str())
                        .unwrap_or("mp3")
                        .to_string();
                    return Ok((bytes, ext));
                }
            }
        }
        let mut tr = track.clone();
        tr.normalize_paths();
        let url = self.full_url(&tr.stream_path);
        let token = self.session().token;

        let mut last_err = "Не удалось загрузить трек".to_string();
        for attempt in 0..2 {
            let req_url = if force_retry || attempt > 0 {
                if url.contains('?') {
                    format!("{url}&retry=1")
                } else {
                    format!("{url}?retry=1")
                }
            } else {
                url.clone()
            };
            let mut req = self.http.get(&req_url).timeout(Duration::from_secs(75));
            if !token.is_empty() {
                req = req.bearer_auth(&token);
            }
            match req.send().await {
                Ok(resp) => {
                    let status = resp.status();
                    if status.as_u16() == 401 {
                        let body = resp.text().await.unwrap_or_default().to_lowercase();
                        if body.contains("unauthorized") {
                            self.clear_session();
                        }
                        return Err("Сессия истекла — войди снова".into());
                    }
                    if !status.is_success() {
                        let code = status.as_u16();
                        last_err = format!("Трек недоступен ({code})");
                        // Retry once on transient 5xx/429 server hiccups
                        if attempt == 0 && (code == 429 || code >= 500) {
                            tokio::time::sleep(Duration::from_millis(1200)).await;
                            continue;
                        }
                        return Err(last_err);
                    }
                    let ct = resp
                        .headers()
                        .get(reqwest::header::CONTENT_TYPE)
                        .and_then(|v| v.to_str().ok())
                        .unwrap_or("audio/mpeg")
                        .to_lowercase();
                    let ext = if ct.contains("mp4") || ct.contains("aac") || ct.contains("m4a") {
                        "m4a"
                    } else if ct.contains("flac") {
                        "flac"
                    } else if ct.contains("ogg") {
                        "ogg"
                    } else {
                        "mp3"
                    }
                    .to_string();
                    match resp.bytes().await {
                        Ok(bytes) => {
                            if bytes.len() < 1024 {
                                last_err = "Пустой аудиофайл".into();
                                if attempt == 0 {
                                    tokio::time::sleep(Duration::from_millis(1000)).await;
                                    continue;
                                }
                                return Err(last_err);
                            }
                            return Ok((bytes.to_vec(), ext));
                        }
                        Err(_) => {
                            last_err = "Обрыв загрузки трека".into();
                            if attempt == 0 {
                                tokio::time::sleep(Duration::from_millis(1000)).await;
                                continue;
                            }
                            return Err(last_err);
                        }
                    }
                }
                Err(_) => {
                    last_err = "Не удалось загрузить трек".into();
                    if attempt == 0 {
                        tokio::time::sleep(Duration::from_millis(1200)).await;
                        continue;
                    }
                    return Err(last_err);
                }
            }
        }
        Err(last_err)
    }

    pub async fn fetch_cover_bytes(&self, path_or_url: &str) -> Option<Vec<u8>> {
        if path_or_url.is_empty() {
            return None;
        }
        let url = self.full_url(path_or_url);
        let token = self.session().token;
        let mut req = self.http.get(&url).timeout(Duration::from_secs(12));
        if !token.is_empty() {
            req = req.bearer_auth(&token);
        }
        let resp = req.send().await.ok()?;
        if !resp.status().is_success() {
            return None;
        }
        let b = resp.bytes().await.ok()?;
        if b.len() < 64 { None } else { Some(b.to_vec()) }
    }

    // ---- FreeWave Connect (PC Receiver, dedicated HTTP client) ----

    async fn connect_get_json<T: DeserializeOwned>(&self, path: &str, timeout_secs: u64) -> Result<T, String> {
        if self.api_base().is_empty() {
            return Err("API URL не настроен".into());
        }
        let token = self.session().token;
        let url = self.full_url(path);
        let mut req = self.connect_http.get(&url).timeout(Duration::from_secs(timeout_secs));
        if !token.is_empty() {
            req = req.bearer_auth(&token);
        }
        let resp = req.send().await.map_err(|_| "Нет связи с медиатекой".to_string())?;
        let status = resp.status();
        if status.as_u16() == 401 {
            let txt = resp.text().await.unwrap_or_default().to_lowercase();
            if txt.contains("unauthorized") {
                self.clear_session();
            }
            return Err("Сессия истекла — войди снова".into());
        }
        if !status.is_success() {
            let txt = resp.text().await.unwrap_or_default();
            if status.as_u16() >= 400 && status.as_u16() < 500 {
                if let Ok(v) = serde_json::from_str::<serde_json::Value>(&txt) {
                    if let Some(msg) = v.get("error").and_then(|e| e.as_str()).filter(|s| !s.trim().is_empty()) {
                        return Err(msg.trim().to_string());
                    }
                }
            }
            return Err(format!("Ошибка сервера ({})", status.as_u16()));
        }
        resp.json::<T>().await.map_err(|e| format!("Ошибка ответа: {e}"))
    }

    async fn connect_post_json<T: DeserializeOwned>(
        &self,
        path: &str,
        body: &serde_json::Value,
        timeout_secs: u64,
    ) -> Result<T, String> {
        if self.api_base().is_empty() {
            return Err("API URL не настроен".into());
        }
        let token = self.session().token;
        let url = self.full_url(path);
        let mut req = self
            .connect_http
            .post(&url)
            .timeout(Duration::from_secs(timeout_secs))
            .json(body);
        if !token.is_empty() {
            req = req.bearer_auth(&token);
        }
        let resp = req.send().await.map_err(|_| "Нет связи с медиатекой".to_string())?;
        let status = resp.status();
        if status.as_u16() == 401 {
            let txt = resp.text().await.unwrap_or_default().to_lowercase();
            if txt.contains("unauthorized") {
                self.clear_session();
            }
            return Err("Сессия истекла — войди снова".into());
        }
        if !status.is_success() {
            let txt = resp.text().await.unwrap_or_default();
            if status.as_u16() >= 400 && status.as_u16() < 500 {
                if let Ok(v) = serde_json::from_str::<serde_json::Value>(&txt) {
                    if let Some(msg) = v.get("error").and_then(|e| e.as_str()).filter(|s| !s.trim().is_empty()) {
                        return Err(msg.trim().to_string());
                    }
                }
            }
            return Err(format!("Ошибка сервера ({})", status.as_u16()));
        }
        resp.json::<T>().await.map_err(|e| format!("Ошибка ответа: {e}"))
    }

    pub async fn connect_register(
        &self,
        device_id: &str,
        name: &str,
        state: &ConnectStatePayload,
    ) -> Result<ConnectRegisterResponse, String> {
        self.connect_post_json(
            "/api/app/connect/register",
            &json!({
                "device_id": device_id,
                "name": name,
                "platform": "windows",
                "can_receive": true,
                "state": state,
            }),
            18,
        )
        .await
    }

    pub async fn connect_unregister(&self, device_id: &str) {
        let _ = self
            .connect_post_json::<serde_json::Value>(
                "/api/app/connect/unregister",
                &json!({ "device_id": device_id }),
                4,
            )
            .await;
    }

    pub async fn connect_poll(&self, device_id: &str, timeout_secs: u64) -> Result<ConnectPollResponse, String> {
        self.connect_get_json(
            &format!(
                "/api/app/connect/poll?device_id={}&timeout={}",
                urlencoding::encode(device_id),
                timeout_secs
            ),
            timeout_secs + 15,
        )
        .await
    }

    // ---- Playlist Import, Sync & Friend Sharing ----

    pub async fn import_playlist(
        &self,
        url: Option<&str>,
        yandex_token: Option<&str>,
        yandex_likes: bool,
        title: Option<&str>,
        text: Option<&str>,
        filename: Option<&str>,
        file_bytes: Option<&[u8]>,
    ) -> Result<ImportPlaylistResponse, String> {
        let mut obj = serde_json::Map::new();
        if let Some(u) = url.filter(|s| !s.trim().is_empty()) {
            obj.insert("url".into(), json!(u.trim()));
        }
        if let Some(tok) = yandex_token.filter(|s| !s.trim().is_empty()) {
            obj.insert("yandex_token".into(), json!(tok.trim()));
        }
        if yandex_likes {
            obj.insert("yandex_likes".into(), json!(true));
        }
        if let Some(t) = title.filter(|s| !s.trim().is_empty()) {
            obj.insert("title".into(), json!(t.trim()));
        }
        if let Some(txt) = text.filter(|s| !s.trim().is_empty()) {
            obj.insert("text".into(), json!(txt.trim()));
        }
        if let Some(fnm) = filename.filter(|s| !s.trim().is_empty()) {
            obj.insert("filename".into(), json!(fnm.trim()));
        }
        if let Some(bytes) = file_bytes.filter(|b| !b.is_empty()) {
            let b64 = base64::engine::general_purpose::STANDARD.encode(bytes);
            obj.insert("file_base64".into(), json!(b64));
        }
        self.post_json("/api/app/playlists/import", &serde_json::Value::Object(obj), true, 90)
            .await
    }

    pub async fn sync_playlist(&self, playlist_id: i64, yandex_token: Option<&str>) -> Result<SyncPlaylistResponse, String> {
        let mut obj = serde_json::Map::new();
        if let Some(tok) = yandex_token.filter(|s| !s.trim().is_empty()) {
            obj.insert("yandex_token".into(), json!(tok.trim()));
        }
        self.post_json(
            &format!("/api/app/playlists/{playlist_id}/sync"),
            &serde_json::Value::Object(obj),
            true,
            75,
        )
        .await
    }

    pub async fn ensure_share_code(&self, playlist_id: i64) -> Result<ShareCodeResponse, String> {
        self.post_json(
            &format!("/api/app/playlists/{playlist_id}/share_code"),
            &json!({}),
            true,
            15,
        )
        .await
    }

    pub async fn fetch_share_users(&self) -> Result<UsersListResponse, String> {
        self.get_json("/api/app/users", 15).await
    }

    pub async fn share_track(&self, track: &Track, recipient_id: i64, note: &str) -> Result<ShareCodeResponse, String> {
        self.post_json(
            "/api/app/share/track",
            &json!({
                "recipient_id": recipient_id,
                "artist": track.artist,
                "title": track.title,
                "album": track.album,
                "duration_s": track.duration_s,
                "catalog_ref": track.catalog_ref,
                "cover_url": track.cover_url,
                "note": note,
            }),
            true,
            15,
        )
        .await
    }

    pub async fn share_playlist(&self, playlist_id: i64, recipient_id: i64, note: &str) -> Result<ShareCodeResponse, String> {
        self.post_json(
            "/api/app/share/playlist",
            &json!({
                "recipient_id": recipient_id,
                "playlist_id": playlist_id,
                "note": note,
            }),
            true,
            20,
        )
        .await
    }

    pub async fn fetch_inbox(&self) -> Result<InboxResponse, String> {
        self.get_json("/api/app/inbox", 18).await
    }

    pub async fn mark_inbox_seen(&self) -> Result<SimpleActionResponse, String> {
        self.post_json("/api/app/inbox/seen", &json!({}), true, 12).await
    }

    pub async fn accept_inbox_item(&self, item_id: i64) -> Result<SimpleActionResponse, String> {
        self.post_json(&format!("/api/app/inbox/{item_id}/accept"), &json!({}), true, 25).await
    }

    pub async fn delete_inbox_item(&self, item_id: i64) -> Result<SimpleActionResponse, String> {
        self.post_json(&format!("/api/app/inbox/{item_id}/delete"), &json!({}), true, 15).await
    }
}

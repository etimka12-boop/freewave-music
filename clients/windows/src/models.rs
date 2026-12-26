use serde::{Deserialize, Serialize};
use std::collections::HashSet;

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct LibraryStats {
    #[serde(default)]
    pub cached_tracks: u64,
    #[serde(default)]
    pub favorites_count: u64,
    #[serde(default)]
    pub playlists_count: u64,
    #[serde(default)]
    pub inbox_unseen: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WaveMode {
    pub id: String,
    pub title: String,
    #[serde(default)]
    pub subtitle: String,
    #[serde(default)]
    pub accent: String,
}

pub fn default_wave_modes() -> Vec<WaveMode> {
    vec![
        WaveMode { id: "balance".into(), title: "Поток".into(), subtitle: "Умный баланс вкуса".into(), accent: "crimson".into() },
        WaveMode { id: "balance:drive".into(), title: "Драйв".into(), subtitle: "Энергия и бас".into(), accent: "orange".into() },
        WaveMode { id: "balance:chill".into(), title: "Чилл".into(), subtitle: "Спокойный грув".into(), accent: "teal".into() },
        WaveMode { id: "balance:deep".into(), title: "Ночь".into(), subtitle: "Глубокая атмосфера".into(), accent: "indigo".into() },
        WaveMode { id: "discovery".into(), title: "Открытия".into(), subtitle: "Свежие находки".into(), accent: "violet".into() },
    ]
}

#[derive(Debug, Clone, Default, Serialize, Deserialize, PartialEq)]
pub struct Track {
    #[serde(default, alias = "track_id")]
    pub id: i64,
    #[serde(default)]
    pub fingerprint: String,
    #[serde(default)]
    pub artist: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub album: String,
    #[serde(default)]
    pub duration_s: i64,
    #[serde(default = "default_bitrate")]
    pub bitrate_kbps: i64,
    #[serde(default)]
    pub source: String,
    #[serde(default = "default_true")]
    pub is_uncensored: bool,
    #[serde(default)]
    pub catalog_ref: String,
    #[serde(default)]
    pub cover_url: String,
    #[serde(default)]
    pub cover_proxy_path: String,
    #[serde(default)]
    pub stream_path: String,
    #[serde(default)]
    pub liked: bool,
}

fn default_bitrate() -> i64 {
    320
}
fn default_true() -> bool {
    true
}

impl Track {
    pub fn unique_key(&self) -> String {
        if !self.fingerprint.is_empty() {
            self.fingerprint.clone()
        } else {
            format!("{}|{}", self.artist.to_lowercase(), self.title.to_lowercase())
        }
    }

    pub fn quality_label(&self) -> String {
        let br = if self.bitrate_kbps > 0 { self.bitrate_kbps } else { 320 };
        if self.is_uncensored {
            format!("{br}k • UNCENSORED")
        } else {
            format!("{br}k")
        }
    }

    /// Fill missing stream_path/cover_proxy_path if a remote Connect command omitted them.
    pub fn normalize_paths(&mut self) {
        if self.fingerprint.is_empty() {
            self.fingerprint = format!("{}|{}", self.artist.to_lowercase(), self.title.to_lowercase());
        }
        if self.stream_path.is_empty() {
            let mut q = Vec::new();
            if self.id > 0 {
                q.push(format!("track_id={}", self.id));
            }
            if !self.fingerprint.is_empty() {
                q.push(format!("fp={}", urlencoding::encode(&self.fingerprint)));
            }
            if !self.artist.is_empty() {
                q.push(format!("artist={}", urlencoding::encode(&self.artist)));
            }
            if !self.title.is_empty() {
                q.push(format!("title={}", urlencoding::encode(&self.title)));
            }
            if !self.catalog_ref.is_empty() {
                q.push(format!("catalog_ref={}", urlencoding::encode(&self.catalog_ref)));
            }
            self.stream_path = format!("/api/app/stream?{}", q.join("&"));
        }
        if self.cover_proxy_path.is_empty() {
            if !self.cover_url.is_empty() {
                self.cover_proxy_path = format!("/api/app/cover?url={}", urlencoding::encode(&self.cover_url));
            } else if !self.artist.is_empty() || !self.title.is_empty() {
                self.cover_proxy_path = format!(
                    "/api/app/cover?artist={}&title={}",
                    urlencoding::encode(&self.artist),
                    urlencoding::encode(&self.title)
                );
            }
        }
    }
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct PlaylistSummary {
    #[serde(default)]
    pub id: i64,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub source: String,
    #[serde(default)]
    pub total_count: usize,
    #[serde(default)]
    pub covers: Vec<String>,
    #[serde(default)]
    pub has_source_url: bool,
    #[serde(default)]
    pub share_code: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ArtistItem {
    #[serde(default)]
    pub artist_id: String,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub nb_fan: u64,
    #[serde(default)]
    pub picture_url: String,
    #[serde(default)]
    pub picture_proxy_path: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ReleaseItem {
    #[serde(default)]
    pub album_id: String,
    #[serde(default)]
    pub release_key: String,
    #[serde(default)]
    pub artist: String,
    #[serde(default)]
    pub artist_id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub record_type: String,
    #[serde(default)]
    pub release_date: String,
    #[serde(default)]
    pub track_count: usize,
    #[serde(default)]
    pub cover_url: String,
    #[serde(default)]
    pub cover_proxy_path: String,
    #[serde(default)]
    pub match_reason: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct HomePayload {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub stats: LibraryStats,
    #[serde(default)]
    pub wave_modes: Vec<WaveMode>,
    #[serde(default)]
    pub recent: Vec<Track>,
    #[serde(default)]
    pub favorites_preview: Vec<Track>,
    #[serde(default)]
    pub playlists: Vec<PlaylistSummary>,
    #[serde(default)]
    pub top_artists: Vec<ArtistItem>,
    #[serde(default)]
    pub new_releases: Vec<ReleaseItem>,
    #[serde(default)]
    pub releases_updated_date: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct AppUserProfile {
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub username: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct AuthExchangeResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub token: String,
    #[serde(default)]
    pub user: AppUserProfile,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct MeResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub user: AppUserProfile,
    #[serde(default)]
    pub stats: Option<LibraryStats>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct FavoritesResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub total: usize,
    #[serde(default)]
    pub tracks: Vec<Track>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct PlaylistsResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub playlists: Vec<PlaylistSummary>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct PlaylistDetailResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub playlist: PlaylistSummary,
    #[serde(default)]
    pub tracks: Vec<Track>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ReleasesResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub releases: Vec<ReleaseItem>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ReleaseDetailResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub album_id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub artist: String,
    #[serde(default)]
    pub release_date: String,
    #[serde(default)]
    pub record_type: String,
    #[serde(default)]
    pub cover_proxy_path: String,
    #[serde(default)]
    pub saved_playlist_id: i64,
    #[serde(default)]
    pub tracks: Vec<Track>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct SavePlaylistResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub saved: bool,
    #[serde(default)]
    pub playlist_id: i64,
    #[serde(default)]
    pub removed_id: i64,
    #[serde(default)]
    pub already_exists: bool,
    #[serde(default)]
    pub playlist: Option<PlaylistSummary>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct SearchPayload {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub query: String,
    #[serde(default)]
    pub artists: Vec<ArtistItem>,
    #[serde(default)]
    pub tracks: Vec<Track>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ArtistDetailResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub artist: ArtistItem,
    #[serde(default)]
    pub tracks: Vec<Track>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct WaveNextResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub mode: String,
    #[serde(default)]
    pub tracks: Vec<Track>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct SessionData {
    #[serde(default)]
    pub token: String,
    #[serde(default)]
    pub user_name: String,
    #[serde(default)]
    pub user_handle: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct PublicInfoResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub app_name: String,
    #[serde(default)]
    pub bot_username: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AppSettings {
    #[serde(default)]
    pub server_url: String,
    #[serde(default = "default_volume")]
    pub volume: f32,
    #[serde(default = "default_crossfade")]
    pub crossfade_secs: f32,
    #[serde(default)]
    pub device_id: String,
    #[serde(default)]
    pub window_width: Option<f32>,
    #[serde(default)]
    pub window_height: Option<f32>,
    #[serde(default)]
    pub window_x: Option<f32>,
    #[serde(default)]
    pub window_y: Option<f32>,
    #[serde(default = "default_true")]
    pub tray_on_close: bool,
    #[serde(default = "default_true")]
    pub tray_on_minimize: bool,
    #[serde(default)]
    pub eq_enabled: bool,
    #[serde(default = "default_eq_preset")]
    pub eq_preset: String,
    #[serde(default)]
    pub eq_bands: [f32; 5],
}

fn default_volume() -> f32 {
    0.85
}
fn default_crossfade() -> f32 {
    4.0
}
fn default_eq_preset() -> String {
    "flat".into()
}

impl Default for AppSettings {
    fn default() -> Self {
        Self {
            server_url: String::new(),
            volume: 0.85,
            crossfade_secs: 4.0,
            device_id: String::new(),
            window_width: None,
            window_height: None,
            window_x: None,
            window_y: None,
            tray_on_close: true,
            tray_on_minimize: true,
            eq_enabled: false,
            eq_preset: "flat".into(),
            eq_bands: [0.0; 5],
        }
    }
}

#[cfg(test)]
mod settings_tests {
    use super::AppSettings;

    #[test]
    fn legacy_settings_json_deserializes_with_tray_defaults() {
        let legacy = r#"{"volume":0.7,"crossfade_secs":2.0,"device_id":"abc123456"}"#;
        let parsed: AppSettings = serde_json::from_str(legacy).unwrap();
        assert!((parsed.volume - 0.7).abs() < 1e-4);
        assert!(parsed.tray_on_close);
        assert!(parsed.tray_on_minimize);
        assert!(!parsed.eq_enabled);
        assert_eq!(parsed.eq_preset, "flat");
        assert_eq!(parsed.eq_bands, [0.0; 5]);
        assert!(parsed.window_width.is_none());
        assert!(parsed.window_height.is_none());
    }
}


#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct BatchFavoritesResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub added: usize,
    #[serde(default)]
    pub total: usize,
    #[serde(default)]
    pub favorites_count: u64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ConnectStatePayload {
    pub track: Option<Track>,
    pub queue: Vec<Track>,
    pub queue_index: usize,
    pub is_playing: bool,
    pub is_buffering: bool,
    pub position: f64,
    pub duration: f64,
    pub volume: f64,
    pub active_wave_mode: Option<String>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ConnectCommand {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub action: String,
    #[serde(default)]
    pub payload: serde_json::Value,
    #[serde(default)]
    pub from_device: String,
    #[serde(default)]
    pub ts: f64,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ConnectRegisterResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub version: u64,
    #[serde(default)]
    pub server_time: f64,
    #[serde(default)]
    pub commands: Vec<ConnectCommand>,
}

fn default_true_poll() -> bool {
    true
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ConnectPollResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default = "default_true_poll")]
    pub registered: bool,
    #[serde(default)]
    pub commands: Vec<ConnectCommand>,
    #[serde(default)]
    pub server_time: f64,
}

pub fn format_duration(secs: f64) -> String {
    if !secs.is_finite() || secs <= 0.0 {
        return "0:00".into();
    }
    let total = secs.floor() as u64;
    format!("{}:{:02}", total / 60, total % 60)
}

pub fn format_bytes(bytes: u64) -> String {
    if bytes >= 1024 * 1024 * 1024 {
        format!("{:.2} ГБ", bytes as f64 / (1024.0 * 1024.0 * 1024.0))
    } else if bytes >= 1024 * 1024 {
        format!("{:.1} МБ", bytes as f64 / (1024.0 * 1024.0))
    } else if bytes >= 1024 {
        format!("{:.0} КБ", bytes as f64 / 1024.0)
    } else {
        format!("{bytes} Б")
    }
}

pub fn release_type_badge(raw: &str) -> &'static str {
    match raw.trim().to_lowercase().as_str() {
        "album" => "Альбом",
        "ep" => "EP",
        "single" => "Сингл",
        _ => "Релиз",
    }
}

pub fn parse_track_artists(artist: &str, title: &str) -> Vec<String> {
    let canonical_duos: HashSet<&'static str> = [
        "король и шут",
        "маша и медведи",
        "miyagi & эндшпиль",
        "мияги & эндшпиль",
        "miyagi и эндшпиль",
        "мияги и эндшпиль",
        "above & beyond",
        "chase & status",
        "simon & garfunkel",
        "hall & oates",
        "of monsters and men",
    ]
    .into_iter()
    .collect();

    let mut out = Vec::new();
    let mut seen = HashSet::new();
    let mut push = |raw: &str| {
        let clean = raw
            .trim()
            .trim_matches(|c: char| matches!(c, '(' | ')' | '[' | ']' | ',' | ';' | '-' | '—' | '–'))
            .trim();
        if clean.len() < 2 {
            return;
        }
        let low = clean.to_lowercase();
        if seen.insert(low) {
            out.push(clean.to_string());
        }
    };

    let low_art = artist.trim().to_lowercase();
    if canonical_duos.contains(low_art.as_str()) {
        push(artist);
    } else {
        let normalized = artist
            .replace(" feat. ", ",")
            .replace(" feat ", ",")
            .replace(" ft. ", ",")
            .replace(" ft ", ",")
            .replace(" Feat. ", ",")
            .replace(" x ", ",")
            .replace(" X ", ",")
            .replace(" × ", ",")
            .replace(" & ", ",")
            .replace(";", ",");
        for part in normalized.split(',') {
            push(part);
        }
    }

    // Extract `(feat. ...)` from title if present
    let t_low = title.to_lowercase();
    for marker in ["(feat. ", "(feat ", "(ft. ", "(ft ", "[feat. ", "[ft. "] {
        if let Some(pos) = t_low.find(marker) {
            let start = pos + marker.len();
            let rest = &title[start..];
            let end = rest.find(|c| c == ')' || c == ']').unwrap_or(rest.len());
            let inner = rest[..end].replace(" & ", ",").replace(" x ", ",");
            for part in inner.split(',') {
                push(part);
            }
        }
    }

    if out.is_empty() && !artist.trim().is_empty() {
        out.push(artist.trim().to_string());
    }
    out
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ShareableUser {
    #[serde(default)]
    pub user_id: i64,
    #[serde(default)]
    pub username: String,
    #[serde(default)]
    pub first_name: String,
    #[serde(default)]
    pub display_name: String,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct UsersListResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub users: Vec<ShareableUser>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct SharedInboxItem {
    #[serde(default)]
    pub id: i64,
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub sender_id: i64,
    #[serde(default)]
    pub sender_name: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub subtitle: String,
    #[serde(default)]
    pub note: String,
    #[serde(default)]
    pub seen: bool,
    #[serde(default)]
    pub created_at: i64,
    #[serde(default)]
    pub track: Option<Track>,
    #[serde(default)]
    pub playlist: Option<PlaylistSummary>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct InboxResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub items: Vec<SharedInboxItem>,
    #[serde(default)]
    pub unseen_count: u64,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ImportPlaylistResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub playlist_id: i64,
    #[serde(default)]
    pub imported_count: usize,
    #[serde(default)]
    pub playlist: Option<PlaylistSummary>,
    #[serde(default)]
    pub error: Option<String>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct SyncPlaylistResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub playlist_id: i64,
    #[serde(default)]
    pub added: usize,
    #[serde(default)]
    pub moved: usize,
    #[serde(default)]
    pub removed: usize,
    #[serde(default)]
    pub total_count: usize,
    #[serde(default)]
    pub playlist: Option<PlaylistSummary>,
    #[serde(default)]
    pub error: Option<String>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ShareCodeResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub share_code: String,
    #[serde(default)]
    pub shared_id: i64,
    #[serde(default)]
    pub error: Option<String>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct SimpleActionResponse {
    #[serde(default)]
    pub ok: bool,
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub playlist_id: i64,
    #[serde(default)]
    pub inbox_unseen: Option<u64>,
    #[serde(default)]
    pub error: Option<String>,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_format_duration() {
        assert_eq!(format_duration(0.0), "0:00");
        assert_eq!(format_duration(65.9), "1:05");
        assert_eq!(format_duration(215.0), "3:35");
    }

    #[test]
    fn test_batch_favorites_response_defaults() {
        let parsed: BatchFavoritesResponse =
            serde_json::from_str(r#"{"ok":true,"added":42,"total":100,"favorites_count":542}"#).unwrap();
        assert!(parsed.ok);
        assert_eq!(parsed.added, 42);
        assert_eq!(parsed.total, 100);
        assert_eq!(parsed.favorites_count, 542);
    }

    #[test]
    fn test_save_playlist_response_defaults() {
        let parsed: SavePlaylistResponse =
            serde_json::from_str(r#"{"ok":true,"saved":true,"playlist_id":16}"#).unwrap();
        assert!(parsed.ok);
        assert!(parsed.saved);
        assert_eq!(parsed.playlist_id, 16);
        assert!(parsed.playlist.is_none());

        let rel: ReleaseDetailResponse =
            serde_json::from_str(r#"{"ok":true,"album_id":"302127","saved_playlist_id":16}"#).unwrap();
        assert_eq!(rel.saved_playlist_id, 16);
    }

    #[test]
    fn test_parse_artists() {
        let a = parse_track_artists("Kizaru, Big Baby Tape", "Bandana (feat. Aarne)");
        assert_eq!(a, vec!["Kizaru", "Big Baby Tape", "Aarne"]);
        let b = parse_track_artists("Король и Шут", "Лесник");
        assert_eq!(b, vec!["Король и Шут"]);
    }
}

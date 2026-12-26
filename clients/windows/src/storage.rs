use crate::models::{AppSettings, HomePayload, PlaylistSummary, SessionData, Track};
use rand::Rng;
use serde::de::DeserializeOwned;
use serde::Serialize;
use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};

#[derive(Debug, Clone)]
pub struct LocalStorage {
    pub data_dir: PathBuf,
    pub audio_dir: PathBuf,
    pub cover_dir: PathBuf,
    pub session_file: PathBuf,
    pub settings_file: PathBuf,
    pub manifest_file: PathBuf,
    pub home_cache_file: PathBuf,
    pub playlists_cache_file: PathBuf,
}

impl LocalStorage {
    pub fn init() -> Self {
        let base_data = dirs::data_local_dir()
            .unwrap_or_else(|| PathBuf::from("."))
            .join("FreeWave");
        let offline_dir = base_data.join("offline");
        let audio_dir = offline_dir.join("audio");
        let cover_dir = offline_dir.join("covers");
        let _ = fs::create_dir_all(&audio_dir);
        let _ = fs::create_dir_all(&cover_dir);

        Self {
            session_file: base_data.join("session.json"),
            settings_file: base_data.join("native_settings.json"),
            manifest_file: offline_dir.join("manifest.json"),
            home_cache_file: base_data.join("native_home_cache.json"),
            playlists_cache_file: base_data.join("native_playlists_cache.json"),
            data_dir: base_data,
            audio_dir,
            cover_dir,
        }
    }

    pub fn load_session(&self) -> SessionData {
        load_json(&self.session_file).unwrap_or_default()
    }

    pub fn save_session(&self, s: &SessionData) {
        save_json(&self.session_file, s);
    }

    pub fn clear_session(&self) {
        let _ = fs::remove_file(&self.session_file);
    }

    pub fn load_settings(&self) -> AppSettings {
        let mut s: AppSettings = load_json(&self.settings_file).unwrap_or_default();
        if s.device_id.len() < 8 {
            let rnd: String = rand::thread_rng()
                .sample_iter(&rand::distributions::Alphanumeric)
                .take(14)
                .map(char::from)
                .collect();
            s.device_id = format!("win-native-{rnd}");
            save_json(&self.settings_file, &s);
        }
        s.volume = s.volume.clamp(0.0, 1.0);
        s.crossfade_secs = s.crossfade_secs.clamp(0.0, 8.0);
        s
    }

    pub fn save_settings(&self, s: &AppSettings) {
        save_json(&self.settings_file, s);
    }

    pub fn load_home_cache(&self) -> Option<HomePayload> {
        load_json(&self.home_cache_file)
    }

    pub fn save_home_cache(&self, h: &HomePayload) {
        save_json(&self.home_cache_file, h);
    }

    pub fn load_playlists_cache(&self) -> Option<Vec<PlaylistSummary>> {
        load_json(&self.playlists_cache_file)
    }

    pub fn save_playlists_cache(&self, list: &[PlaylistSummary]) {
        save_json(&self.playlists_cache_file, &list);
    }

    pub fn load_playlist_tracks_cache(&self, playlist_id: i64, is_favorites: bool) -> Option<Vec<Track>> {
        let fname = if is_favorites {
            "playlist_cache_fav.json".to_string()
        } else {
            format!("playlist_cache_{playlist_id}.json")
        };
        load_json(&self.data_dir.join(fname))
    }

    pub fn save_playlist_tracks_cache(&self, playlist_id: i64, is_favorites: bool, tracks: &[Track]) {
        let fname = if is_favorites {
            "playlist_cache_fav.json".to_string()
        } else {
            format!("playlist_cache_{playlist_id}.json")
        };
        save_json(&self.data_dir.join(fname), &tracks);
    }

    pub fn load_offline_manifest(&self) -> Vec<Track> {
        let raw: Vec<Track> = load_json(&self.manifest_file).unwrap_or_default();
        raw.into_iter()
            .filter(|t| self.find_local_audio(&t.unique_key()).is_some())
            .collect()
    }

    pub fn save_offline_manifest(&self, list: &[Track]) {
        save_json(&self.manifest_file, &list);
    }

    pub fn offline_key_set(&self, list: &[Track]) -> HashSet<String> {
        list.iter().map(|t| t.unique_key()).collect()
    }

    pub fn total_offline_bytes(&self) -> u64 {
        let mut total = 0u64;
        for dir in [&self.audio_dir, &self.cover_dir] {
            if let Ok(entries) = fs::read_dir(dir) {
                for ent in entries.flatten() {
                    if let Ok(meta) = ent.metadata() {
                        if meta.is_file() {
                            total = total.saturating_add(meta.len());
                        }
                    }
                }
            }
        }
        total
    }

    pub fn find_local_audio(&self, key: &str) -> Option<PathBuf> {
        let sk = safe_key(key);
        for ext in ["mp3", "m4a", "flac", "ogg", "wav"] {
            let p = self.audio_dir.join(format!("{sk}.{ext}"));
            if p.is_file() {
                return Some(p);
            }
        }
        None
    }

    pub fn find_local_cover(&self, key: &str) -> Option<PathBuf> {
        let sk = safe_key(key);
        for ext in ["jpg", "jpeg", "png", "webp"] {
            let p = self.cover_dir.join(format!("{sk}.{ext}"));
            if p.is_file() {
                return Some(p);
            }
        }
        None
    }

    pub fn save_offline_track(
        &self,
        track: &Track,
        audio_bytes: &[u8],
        audio_ext: &str,
        cover_bytes: Option<&[u8]>,
    ) -> std::io::Result<Vec<Track>> {
        let key = track.unique_key();
        let sk = safe_key(&key);
        let ext = match audio_ext {
            "m4a" | "flac" | "ogg" | "wav" => audio_ext,
            _ => "mp3",
        };
        let audio_path = self.audio_dir.join(format!("{sk}.{ext}"));
        let tmp_path = self.audio_dir.join(format!("{sk}.{ext}.part"));
        fs::write(&tmp_path, audio_bytes)?;
        let _ = fs::remove_file(&audio_path);
        fs::rename(&tmp_path, &audio_path)?;

        if let Some(cb) = cover_bytes {
            if !cb.is_empty() {
                let cov_path = self.cover_dir.join(format!("{sk}.jpg"));
                let _ = fs::write(&cov_path, cb);
            }
        }

        let mut list = self.load_offline_manifest();
        list.retain(|t| t.unique_key() != key);
        let mut saved = track.clone();
        saved.normalize_paths();
        list.insert(0, saved);
        self.save_offline_manifest(&list);
        Ok(list)
    }

    pub fn remove_offline_track(&self, key: &str) -> Vec<Track> {
        let sk = safe_key(key);
        for ext in ["mp3", "m4a", "flac", "ogg", "wav"] {
            let _ = fs::remove_file(self.audio_dir.join(format!("{sk}.{ext}")));
        }
        for ext in ["jpg", "jpeg", "png", "webp"] {
            let _ = fs::remove_file(self.cover_dir.join(format!("{sk}.{ext}")));
        }
        let mut list = self.load_offline_manifest();
        list.retain(|t| t.unique_key() != key);
        self.save_offline_manifest(&list);
        list
    }

    pub fn clear_offline_all(&self) {
        for dir in [&self.audio_dir, &self.cover_dir] {
            if let Ok(entries) = fs::read_dir(dir) {
                for ent in entries.flatten() {
                    let _ = fs::remove_file(ent.path());
                }
            }
        }
        self.save_offline_manifest(&[]);
    }
}

pub fn safe_key(key: &str) -> String {
    let mut out = String::with_capacity(key.len().min(96));
    for ch in key.chars() {
        if ch.is_ascii_alphanumeric() || ch == '-' || ch == '_' {
            out.push(ch);
        } else {
            out.push('_');
        }
        if out.len() >= 96 {
            break;
        }
    }
    if out.is_empty() {
        "track".into()
    } else {
        out
    }
}

pub fn append_diag_log(line: &str) {
    use std::io::Write;
    use std::time::{SystemTime, UNIX_EPOCH};

    let dir = dirs::data_local_dir()
        .unwrap_or_else(|| PathBuf::from("."))
        .join("FreeWave");
    let _ = fs::create_dir_all(&dir);
    let path = dir.join("crash.log");
    let truncate = fs::metadata(&path).map(|m| m.len() > 131_072).unwrap_or(false);
    let ts = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let mut opts = fs::OpenOptions::new();
    opts.create(true).write(true);
    if truncate {
        opts.truncate(true);
    } else {
        opts.append(true);
    }
    if let Ok(mut f) = opts.open(&path) {
        let _ = writeln!(f, "[{ts}] {line}");
    }
}

pub fn get_device_name() -> String {
    std::env::var("COMPUTERNAME")
        .or_else(|_| std::env::var("HOSTNAME"))
        .ok()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| "Windows PC".to_string())
}

fn load_json<T: DeserializeOwned>(path: &Path) -> Option<T> {
    let raw = fs::read_to_string(path).ok()?;
    serde_json::from_str(&raw).ok()
}

fn save_json<T: Serialize>(path: &Path, val: &T) {
    if let Ok(raw) = serde_json::to_string_pretty(val) {
        let tmp = path.with_extension("tmp");
        if fs::write(&tmp, raw).is_ok() {
            let _ = fs::remove_file(path);
            let _ = fs::rename(&tmp, path);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_safe_key() {
        assert_eq!(safe_key("nle choppa::beat box"), "nle_choppa__beat_box");
    }
}

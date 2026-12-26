use crate::models::Track;
use souvlaki::{MediaControlEvent, MediaControls, MediaMetadata, MediaPlayback, MediaPosition, PlatformConfig};
use std::ffi::c_void;
use std::path::PathBuf;
use std::time::Duration;

#[derive(Debug, Clone)]
pub enum SmtcAction {
    Play,
    Pause,
    Toggle,
    Next,
    Previous,
    Stop,
    Seek(f64),
}

pub struct SmtcBridge {
    controls: Option<MediaControls>,
    last_track_key: String,
    last_playing: Option<bool>,
}

impl SmtcBridge {
    pub fn new(hwnd: Option<*mut c_void>, on_action: impl Fn(SmtcAction) + Send + 'static) -> Self {
        let cfg = PlatformConfig {
            dbus_name: "freewave",
            display_name: "FreeWave",
            hwnd,
        };
        let mut controls = MediaControls::new(cfg).ok();
        if let Some(ref mut ctrl) = controls {
            let _ = ctrl.attach(move |ev: MediaControlEvent| match ev {
                MediaControlEvent::Play => on_action(SmtcAction::Play),
                MediaControlEvent::Pause => on_action(SmtcAction::Pause),
                MediaControlEvent::Toggle => on_action(SmtcAction::Toggle),
                MediaControlEvent::Next => on_action(SmtcAction::Next),
                MediaControlEvent::Previous => on_action(SmtcAction::Previous),
                MediaControlEvent::Stop => on_action(SmtcAction::Stop),
                MediaControlEvent::SetPosition(MediaPosition(d)) => on_action(SmtcAction::Seek(d.as_secs_f64())),
                _ => {}
            });
        }
        Self {
            controls,
            last_track_key: String::new(),
            last_playing: None,
        }
    }

    pub fn update_track(&mut self, track: Option<&Track>, cover_file: Option<&PathBuf>, duration_secs: f64) {
        let Some(ref mut ctrl) = self.controls else { return };
        let Some(tr) = track else {
            if !self.last_track_key.is_empty() {
                self.last_track_key.clear();
                let _ = ctrl.set_playback(MediaPlayback::Stopped);
            }
            return;
        };

        let key = format!("{}|{}", tr.unique_key(), cover_file.is_some());
        if key == self.last_track_key {
            return;
        }
        self.last_track_key = key;

        let cover_url = cover_file.and_then(|p| {
            let s = p.to_string_lossy().replace('\\', "/");
            if s.is_empty() { None } else { Some(format!("file:///{s}")) }
        });
        let dur = if duration_secs > 0.0 {
            Some(Duration::from_secs_f64(duration_secs))
        } else if tr.duration_s > 0 {
            Some(Duration::from_secs(tr.duration_s as u64))
        } else {
            None
        };

        let _ = ctrl.set_metadata(MediaMetadata {
            title: Some(tr.title.as_str()),
            artist: Some(tr.artist.as_str()),
            album: Some(if tr.album.is_empty() { "FreeWave" } else { tr.album.as_str() }),
            duration: dur,
            cover_url: cover_url.as_deref(),
        });
    }

    pub fn update_playback(&mut self, is_playing: bool, position_secs: f64, force: bool) {
        let Some(ref mut ctrl) = self.controls else { return };
        if !force && self.last_playing == Some(is_playing) {
            return;
        }
        self.last_playing = Some(is_playing);
        let pos = Some(MediaPosition(Duration::from_secs_f64(position_secs.max(0.0))));
        let state = if is_playing {
            MediaPlayback::Playing { progress: pos }
        } else {
            MediaPlayback::Paused { progress: pos }
        };
        let _ = ctrl.set_playback(state);
    }
}

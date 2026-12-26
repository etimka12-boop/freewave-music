use crate::api::ApiClient;
use egui::{ColorImage, Context, TextureHandle, TextureOptions};
use std::collections::{HashMap, HashSet};
use std::sync::{mpsc, Arc};
use tokio::sync::Semaphore;

const MAX_TEXTURES: usize = 320;
const MAX_CONCURRENT_FETCHES: usize = 6;

pub struct DecodedCover {
    pub key: String,
    pub image: ColorImage,
}

pub struct CoverCache {
    textures: HashMap<String, (TextureHandle, u64)>,
    access_tick: u64,
    inflight: HashSet<String>,
    failed: HashSet<String>,
    fetch_sem: Arc<Semaphore>,
    tx: mpsc::Sender<DecodedCover>,
    rx: mpsc::Receiver<DecodedCover>,
}

#[cfg(test)]
fn select_lru_victim(entries: &HashMap<String, u64>) -> Option<String> {
    entries
        .iter()
        .min_by_key(|(_, &tick)| tick)
        .map(|(k, _)| k.clone())
}

impl CoverCache {
    pub fn new() -> Self {
        let (tx, rx) = mpsc::channel();
        Self {
            textures: HashMap::new(),
            access_tick: 0,
            inflight: HashSet::new(),
            failed: HashSet::new(),
            fetch_sem: Arc::new(Semaphore::new(MAX_CONCURRENT_FETCHES)),
            tx,
            rx,
        }
    }

    fn next_tick(&mut self) -> u64 {
        self.access_tick = self.access_tick.wrapping_add(1);
        self.access_tick
    }

    pub fn poll_ready(&mut self, ctx: &Context) {
        let mut uploaded = 0usize;
        let mut hit_cap = false;
        while uploaded < 12 {
            match self.rx.try_recv() {
                Ok(item) => {
                    self.inflight.remove(&item.key);
                    if item.image.size[0] == 0 {
                        self.failed.insert(item.key);
                        continue;
                    }
                    let tick = self.next_tick();
                    let tex = ctx.load_texture(item.key.clone(), item.image, TextureOptions::LINEAR);
                    self.textures.insert(item.key, (tex, tick));
                    while self.textures.len() > MAX_TEXTURES {
                        let victim = self
                            .textures
                            .iter()
                            .min_by_key(|(_, (_, t))| *t)
                            .map(|(k, _)| k.clone());
                        if let Some(old_key) = victim {
                            self.textures.remove(&old_key);
                        } else {
                            break;
                        }
                    }
                    uploaded += 1;
                    if uploaded == 12 {
                        hit_cap = true;
                    }
                }
                Err(_) => break,
            }
        }
        if hit_cap {
            ctx.request_repaint();
        }
    }

    pub fn get_or_load(
        &mut self,
        ctx: &Context,
        rt: &tokio::runtime::Handle,
        api: &ApiClient,
        cache_key: &str,
        proxy_path: &str,
        offline_track_key: Option<&str>,
    ) -> Option<egui::TextureId> {
        if cache_key.is_empty() {
            return None;
        }
        if self.textures.contains_key(cache_key) {
            let tick = self.next_tick();
            if let Some((tex, last_used)) = self.textures.get_mut(cache_key) {
                *last_used = tick;
                return Some(tex.id());
            }
        }
        if self.inflight.contains(cache_key) || self.failed.contains(cache_key) {
            return None;
        }
        if proxy_path.is_empty() && offline_track_key.is_none() {
            return None;
        }

        self.inflight.insert(cache_key.to_string());
        let tx = self.tx.clone();
        let api_c = api.clone();
        let sem = self.fetch_sem.clone();
        let key_owned = cache_key.to_string();
        let path_owned = proxy_path.to_string();
        let off_key = offline_track_key.map(|s| s.to_string());
        let ctx_c = ctx.clone();

        rt.spawn(async move {
            let _permit = sem.acquire_owned().await.ok();
            let mut raw_bytes: Option<Vec<u8>> = None;
            if let Some(ref ok) = off_key {
                if let Some(local) = api_c.storage.find_local_cover(ok) {
                    raw_bytes = std::fs::read(local).ok();
                }
            }
            if raw_bytes.is_none() && !path_owned.is_empty() {
                raw_bytes = api_c.fetch_cover_bytes(&path_owned).await;
            }

            let decoded = raw_bytes
                .and_then(|b| image::load_from_memory(&b).ok())
                .map(|img| {
                    let thumb = img.thumbnail(160, 160).to_rgba8();
                    let (w, h) = thumb.dimensions();
                    ColorImage::from_rgba_unmultiplied([w as usize, h as usize], thumb.as_raw())
                })
                .unwrap_or_else(|| ColorImage::new([0, 0], egui::Color32::TRANSPARENT));

            let _ = tx.send(DecodedCover {
                key: key_owned,
                image: decoded,
            });
            ctx_c.request_repaint();
        });
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_lru_evicts_oldest_not_visible() {
        let mut ticks = HashMap::new();
        ticks.insert("visible_top".to_string(), 500);
        ticks.insert("scrolled_away".to_string(), 12);
        ticks.insert("visible_mid".to_string(), 501);
        assert_eq!(select_lru_victim(&ticks).as_deref(), Some("scrolled_away"));
    }
}

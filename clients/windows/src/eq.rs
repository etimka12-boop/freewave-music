use rodio::source::SeekError;
use rodio::{ChannelCount, Sample, SampleRate, Source};
use std::f64::consts::PI;
use std::sync::atomic::{AtomicBool, AtomicI32, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

pub const EQ_BANDS: usize = 5;
pub const EQ_MIN_DB: f32 = -12.0;
pub const EQ_MAX_DB: f32 = 12.0;

pub const EQ_FREQS: [f64; EQ_BANDS] = [60.0, 230.0, 910.0, 3600.0, 14000.0];
pub const EQ_LABELS: [&str; EQ_BANDS] = ["60 Гц", "230 Гц", "910 Гц", "3.6 кГц", "14 кГц"];

#[derive(Debug, Clone, Copy)]
pub struct EqPreset {
    pub id: &'static str,
    pub label: &'static str,
    pub gains: [f32; EQ_BANDS],
}

pub const EQ_PRESETS: &[EqPreset] = &[
    EqPreset { id: "flat", label: "Ровный", gains: [0.0, 0.0, 0.0, 0.0, 0.0] },
    EqPreset { id: "bass", label: "Бас-буст", gains: [6.0, 4.0, 0.0, 1.0, 2.0] },
    EqPreset { id: "rock", label: "Рок", gains: [4.0, 2.0, -1.0, 3.0, 4.0] },
    EqPreset { id: "pop", label: "Поп", gains: [-1.0, 2.0, 4.0, 2.0, -1.0] },
    EqPreset { id: "electronic", label: "Электроника", gains: [5.0, 3.0, 0.0, 2.0, 5.0] },
    EqPreset { id: "vocal", label: "Вокал", gains: [-2.0, 0.0, 4.0, 4.0, 1.0] },
    EqPreset { id: "night", label: "Ночной", gains: [2.0, 1.0, -1.0, -2.0, -3.0] },
];

pub fn preset_by_id(id: &str) -> Option<&'static EqPreset> {
    EQ_PRESETS.iter().find(|p| p.id == id)
}

pub fn preset_label(id: &str) -> &'static str {
    if id == "custom" {
        return "Свой";
    }
    preset_by_id(id).map(|p| p.label).unwrap_or("Свой")
}

#[derive(Debug, Clone)]
pub struct EqState {
    pub enabled: bool,
    pub preset: String,
    pub bands: [f32; EQ_BANDS],
}

impl Default for EqState {
    fn default() -> Self {
        Self {
            enabled: false,
            preset: "flat".into(),
            bands: [0.0; EQ_BANDS],
        }
    }
}

pub struct EqShared {
    enabled: AtomicBool,
    gains_tenths: [AtomicI32; EQ_BANDS],
    revision: AtomicU64,
    preset: Mutex<String>,
}

impl EqShared {
    pub fn new(init: EqState) -> Self {
        let gains_tenths = std::array::from_fn(|i| {
            let clamped = init.bands[i].clamp(EQ_MIN_DB, EQ_MAX_DB);
            AtomicI32::new((clamped * 10.0).round() as i32)
        });
        Self {
            enabled: AtomicBool::new(init.enabled),
            gains_tenths,
            revision: AtomicU64::new(1),
            preset: Mutex::new(if init.preset.is_empty() { "flat".into() } else { init.preset }),
        }
    }

    pub fn snapshot(&self) -> EqState {
        let enabled = self.enabled.load(Ordering::Relaxed);
        let bands = std::array::from_fn(|i| self.gains_tenths[i].load(Ordering::Relaxed) as f32 / 10.0);
        let preset = self.preset.lock().unwrap_or_else(|e| e.into_inner()).clone();
        EqState { enabled, preset, bands }
    }

    pub fn revision(&self) -> u64 {
        self.revision.load(Ordering::Acquire)
    }

    pub fn is_enabled(&self) -> bool {
        self.enabled.load(Ordering::Relaxed)
    }

    pub fn set_enabled(&self, enabled: bool) {
        self.enabled.store(enabled, Ordering::Relaxed);
        self.revision.fetch_add(1, Ordering::Release);
    }

    pub fn set_band(&self, idx: usize, db: f32) {
        if idx >= EQ_BANDS {
            return;
        }
        let clamped = db.clamp(EQ_MIN_DB, EQ_MAX_DB);
        self.gains_tenths[idx].store((clamped * 10.0).round() as i32, Ordering::Relaxed);
        self.enabled.store(true, Ordering::Relaxed);
        {
            let mut p = self.preset.lock().unwrap_or_else(|e| e.into_inner());
            *p = "custom".into();
        }
        self.revision.fetch_add(1, Ordering::Release);
    }

    pub fn apply_preset(&self, id: &str) {
        if let Some(p) = preset_by_id(id) {
            for i in 0..EQ_BANDS {
                self.gains_tenths[i].store((p.gains[i] * 10.0).round() as i32, Ordering::Relaxed);
            }
            self.enabled.store(true, Ordering::Relaxed);
            {
                let mut cur = self.preset.lock().unwrap_or_else(|e| e.into_inner());
                *cur = p.id.into();
            }
            self.revision.fetch_add(1, Ordering::Release);
        }
    }

    pub fn reset(&self) {
        for i in 0..EQ_BANDS {
            self.gains_tenths[i].store(0, Ordering::Relaxed);
        }
        {
            let mut cur = self.preset.lock().unwrap_or_else(|e| e.into_inner());
            *cur = "flat".into();
        }
        self.revision.fetch_add(1, Ordering::Release);
    }

    fn read_audio_params(&self) -> (bool, [f32; EQ_BANDS]) {
        let enabled = self.enabled.load(Ordering::Relaxed);
        let bands = std::array::from_fn(|i| self.gains_tenths[i].load(Ordering::Relaxed) as f32 / 10.0);
        (enabled, bands)
    }
}

#[derive(Debug, Clone, Copy)]
struct BiquadCoeffs {
    b0: f64,
    b1: f64,
    b2: f64,
    a1: f64,
    a2: f64,
}

impl BiquadCoeffs {
    const IDENTITY: Self = Self { b0: 1.0, b1: 0.0, b2: 0.0, a1: 0.0, a2: 0.0 };
}

#[derive(Debug, Clone, Copy, Default)]
struct BiquadState {
    z1: f64,
    z2: f64,
}

impl BiquadState {
    #[inline(always)]
    fn process(&mut self, x: f64, c: &BiquadCoeffs) -> f64 {
        let y = c.b0 * x + self.z1;
        self.z1 = c.b1 * x - c.a1 * y + self.z2;
        self.z2 = c.b2 * x - c.a2 * y;
        y
    }
}

/// RBJ Audio EQ Cookbook biquad design (Band 0: Low-Shelf, Bands 1..=3: Peaking, Band 4: High-Shelf).
fn compute_band_coeffs(band_idx: usize, sample_rate: f64, gain_db: f64) -> BiquadCoeffs {
    if gain_db.abs() < 0.05 || sample_rate < 8000.0 {
        return BiquadCoeffs::IDENTITY;
    }
    let f0 = EQ_FREQS[band_idx].min(sample_rate * 0.45);
    let a = 10.0_f64.powf(gain_db / 40.0);
    let w0 = 2.0 * PI * f0 / sample_rate;
    let cos_w0 = w0.cos();
    let sin_w0 = w0.sin();

    let (b0, b1, b2, a0, a1, a2) = match band_idx {
        0 => {
            // Low-shelf (S = 1.0)
            let alpha = sin_w0 * std::f64::consts::FRAC_1_SQRT_2;
            let beta = 2.0 * a.sqrt() * alpha;
            (
                a * ((a + 1.0) - (a - 1.0) * cos_w0 + beta),
                2.0 * a * ((a - 1.0) - (a + 1.0) * cos_w0),
                a * ((a + 1.0) - (a - 1.0) * cos_w0 - beta),
                (a + 1.0) + (a - 1.0) * cos_w0 + beta,
                -2.0 * ((a - 1.0) + (a + 1.0) * cos_w0),
                (a + 1.0) + (a - 1.0) * cos_w0 - beta,
            )
        }
        4 => {
            // High-shelf (S = 1.0)
            let alpha = sin_w0 * std::f64::consts::FRAC_1_SQRT_2;
            let beta = 2.0 * a.sqrt() * alpha;
            (
                a * ((a + 1.0) + (a - 1.0) * cos_w0 + beta),
                -2.0 * a * ((a - 1.0) + (a + 1.0) * cos_w0),
                a * ((a + 1.0) + (a - 1.0) * cos_w0 - beta),
                (a + 1.0) - (a - 1.0) * cos_w0 + beta,
                2.0 * ((a - 1.0) - (a + 1.0) * cos_w0),
                (a + 1.0) - (a - 1.0) * cos_w0 - beta,
            )
        }
        _ => {
            // Peaking EQ (Q = 1.0)
            let alpha = sin_w0 / 2.0;
            (
                1.0 + alpha * a,
                -2.0 * cos_w0,
                1.0 - alpha * a,
                1.0 + alpha / a,
                -2.0 * cos_w0,
                1.0 - alpha / a,
            )
        }
    };

    if a0.abs() < 1e-12 {
        return BiquadCoeffs::IDENTITY;
    }
    let inv = 1.0 / a0;
    BiquadCoeffs {
        b0: b0 * inv,
        b1: b1 * inv,
        b2: b2 * inv,
        a1: a1 * inv,
        a2: a2 * inv,
    }
}

fn compute_preamp(bands: &[f32; EQ_BANDS]) -> f64 {
    let max_boost = bands.iter().copied().fold(0.0_f32, f32::max) as f64;
    if max_boost <= 0.05 {
        1.0
    } else {
        10.0_f64.powf((-0.45 * max_boost) / 20.0)
    }
}

#[inline(always)]
fn soft_limit(x: f64) -> f32 {
    if !x.is_finite() {
        return 0.0;
    }
    let ax = x.abs();
    if ax <= 0.90 {
        x as f32
    } else {
        let y = 0.90 + 0.10 * ((ax - 0.90) / 0.10).tanh();
        (x.signum() * y) as f32
    }
}

/// Evaluates combined EQ frequency response (dB) at `freq_hz` for UI curve visualization.
pub fn frequency_response_db(bands: &[f32; EQ_BANDS], freq_hz: f64, sample_rate: f64) -> f32 {
    let w = 2.0 * PI * freq_hz / sample_rate;
    let cos1 = w.cos();
    let sin1 = w.sin();
    let cos2 = (2.0 * w).cos();
    let sin2 = (2.0 * w).sin();

    let mut total_mag_sq = 1.0_f64;
    for i in 0..EQ_BANDS {
        let c = compute_band_coeffs(i, sample_rate, bands[i] as f64);
        let nr = c.b0 + c.b1 * cos1 + c.b2 * cos2;
        let ni = -c.b1 * sin1 - c.b2 * sin2;
        let dr = 1.0 + c.a1 * cos1 + c.a2 * cos2;
        let di = -c.a1 * sin1 - c.a2 * sin2;
        let num = nr * nr + ni * ni;
        let den = (dr * dr + di * di).max(1e-18);
        total_mag_sq *= num / den;
    }
    (10.0 * total_mag_sq.max(1e-12).log10()).clamp(EQ_MIN_DB as f64, EQ_MAX_DB as f64) as f32
}

/// Zero-allocation real-time 5-band biquad EQ wrapper around any `rodio::Source`.
pub struct EqSource<S> {
    inner: S,
    shared: Arc<EqShared>,
    channels: usize,
    sample_rate: u32,
    cur_ch: usize,
    sample_counter: u32,
    seen_rev: u64,
    active: bool,
    preamp: f64,
    coeffs: [BiquadCoeffs; EQ_BANDS],
    states: Vec<[BiquadState; EQ_BANDS]>,
}

impl<S: Source<Item = Sample>> EqSource<S> {
    pub fn new(inner: S, shared: Arc<EqShared>) -> Self {
        let ch = (inner.channels() as usize).max(1);
        let sr = inner.sample_rate().max(8000);
        let mut src = Self {
            inner,
            shared,
            channels: ch,
            sample_rate: sr,
            cur_ch: 0,
            sample_counter: 0,
            seen_rev: 0,
            active: false,
            preamp: 1.0,
            coeffs: [BiquadCoeffs::IDENTITY; EQ_BANDS],
            states: vec![[BiquadState::default(); EQ_BANDS]; ch],
        };
        src.sync_params();
        src
    }

    fn sync_params(&mut self) {
        let rev = self.shared.revision();
        if rev == self.seen_rev {
            return;
        }
        self.seen_rev = rev;
        let (enabled, bands) = self.shared.read_audio_params();
        let any_nonzero = bands.iter().any(|g| g.abs() >= 0.05);
        self.active = enabled && any_nonzero;
        self.preamp = compute_preamp(&bands);
        let sr = self.sample_rate as f64;
        for i in 0..EQ_BANDS {
            self.coeffs[i] = compute_band_coeffs(i, sr, bands[i] as f64);
        }
        if !self.active {
            self.reset_states();
        }
    }

    fn reset_states(&mut self) {
        for ch in &mut self.states {
            *ch = [BiquadState::default(); EQ_BANDS];
        }
        self.cur_ch = 0;
    }
}

impl<S: Source<Item = Sample>> Iterator for EqSource<S> {
    type Item = Sample;

    #[inline]
    fn next(&mut self) -> Option<Sample> {
        let raw = self.inner.next()?;
        if (self.sample_counter & 63) == 0 {
            self.sync_params();
        }
        self.sample_counter = self.sample_counter.wrapping_add(1);

        if !self.active {
            return Some(raw);
        }

        let ch_idx = self.cur_ch;
        self.cur_ch += 1;
        if self.cur_ch >= self.channels {
            self.cur_ch = 0;
        }

        let mut x = (raw as f64) * self.preamp;
        let ch_states = &mut self.states[ch_idx];
        for b in 0..EQ_BANDS {
            x = ch_states[b].process(x, &self.coeffs[b]);
        }
        Some(soft_limit(x))
    }
}

impl<S: Source<Item = Sample>> Source for EqSource<S> {
    fn current_span_len(&self) -> Option<usize> {
        self.inner.current_span_len()
    }

    fn channels(&self) -> ChannelCount {
        self.inner.channels()
    }

    fn sample_rate(&self) -> SampleRate {
        self.inner.sample_rate()
    }

    fn total_duration(&self) -> Option<Duration> {
        self.inner.total_duration()
    }

    fn try_seek(&mut self, pos: Duration) -> Result<(), SeekError> {
        let res = self.inner.try_seek(pos);
        if res.is_ok() {
            self.reset_states();
        }
        res
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct SineSource {
        freq: f64,
        sr: u32,
        amp: f32,
        idx: usize,
        len: usize,
    }

    impl Iterator for SineSource {
        type Item = Sample;
        fn next(&mut self) -> Option<Sample> {
            if self.idx >= self.len {
                return None;
            }
            let t = self.idx as f64 / self.sr as f64;
            self.idx += 1;
            Some(self.amp * (2.0 * PI * self.freq * t).sin() as f32)
        }
    }

    impl Source for SineSource {
        fn current_span_len(&self) -> Option<usize> {
            None
        }
        fn channels(&self) -> ChannelCount {
            1
        }
        fn sample_rate(&self) -> SampleRate {
            self.sr
        }
        fn total_duration(&self) -> Option<Duration> {
            Some(Duration::from_secs_f64(self.len as f64 / self.sr as f64))
        }
    }

    fn rms(samples: &[f32]) -> f64 {
        let sum: f64 = samples.iter().map(|&s| (s as f64) * (s as f64)).sum();
        (sum / samples.len().max(1) as f64).sqrt()
    }

    #[test]
    fn test_eq_bypass_is_bit_exact() {
        let shared = Arc::new(EqShared::new(EqState::default()));
        let raw: Vec<f32> = SineSource { freq: 440.0, sr: 44100, amp: 0.5, idx: 0, len: 512 }.collect();
        let processed: Vec<f32> = EqSource::new(
            SineSource { freq: 440.0, sr: 44100, amp: 0.5, idx: 0, len: 512 },
            shared,
        )
        .collect();
        assert_eq!(raw, processed);
    }

    #[test]
    fn test_eq_bass_boost_selectivity() {
        let shared = Arc::new(EqShared::new(EqState {
            enabled: true,
            preset: "custom".into(),
            bands: [12.0, 0.0, 0.0, 0.0, 0.0],
        }));
        let low: Vec<f32> = EqSource::new(
            SineSource { freq: 30.0, sr: 44100, amp: 0.25, idx: 0, len: 8820 },
            shared.clone(),
        )
        .collect();
        let high: Vec<f32> = EqSource::new(
            SineSource { freq: 5000.0, sr: 44100, amp: 0.25, idx: 0, len: 8820 },
            shared,
        )
        .collect();
        let low_rms = rms(&low[2000..]);
        let high_rms = rms(&high[2000..]);
        assert!(
            low_rms > high_rms * 2.2,
            "60 Hz should be boosted far above 5 kHz (low_rms={low_rms:.4}, high_rms={high_rms:.4})"
        );
    }

    #[test]
    fn test_eq_soft_limiter_keeps_output_within_unity() {
        let shared = Arc::new(EqShared::new(EqState {
            enabled: true,
            preset: "custom".into(),
            bands: [12.0; EQ_BANDS],
        }));
        let out: Vec<f32> = EqSource::new(
            SineSource { freq: 230.0, sr: 44100, amp: 1.0, idx: 0, len: 4096 },
            shared,
        )
        .collect();
        assert!(out.iter().all(|s| s.is_finite() && s.abs() <= 1.0));
    }
}

/**
 * Minimal, tactile Web Audio micro-sound engine for Let More Happen.
 * Synthesizes whisper-quiet mechanical/organic UI clicks using Web Audio API
 * (zero external audio files, zero network latency, respects user mute toggle).
 */

const SOUND_STORAGE_KEY = "lmh_sound_enabled";

let audioCtx: AudioContext | null = null;
let soundEnabled = (() => {
  try {
    const saved = localStorage.getItem(SOUND_STORAGE_KEY);
    return saved === null ? true : saved === "true";
  } catch {
    return true;
  }
})();

function getAudioContext(): AudioContext | null {
  if (typeof window === "undefined") return null;
  const Ctx = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!Ctx) return null;
  if (!audioCtx) {
    audioCtx = new Ctx();
  }
  if (audioCtx.state === "suspended") {
    audioCtx.resume().catch(() => {});
  }
  return audioCtx;
}

export function isSoundEnabled(): boolean {
  return soundEnabled;
}

export function setSoundEnabled(next: boolean): void {
  soundEnabled = next;
  try {
    localStorage.setItem(SOUND_STORAGE_KEY, String(next));
  } catch {
    // ignore storage errors
  }
  if (next) {
    playUiSound("toggle");
  }
}

export type UiSoundKind = "click" | "nav" | "toggle" | "success";

export function playUiSound(kind: UiSoundKind = "click"): void {
  if (!soundEnabled) return;
  const ctx = getAudioContext();
  if (!ctx) return;

  try {
    const now = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    const filter = ctx.createBiquadFilter();

    filter.type = "lowpass";

    if (kind === "nav") {
      // Soft wooden/studio tap for switching sections
      osc.type = "triangle";
      osc.frequency.setValueAtTime(520, now);
      osc.frequency.exponentialRampToValueAtTime(240, now + 0.042);
      filter.frequency.setValueAtTime(1600, now);
      gain.gain.setValueAtTime(0.0001, now);
      gain.gain.linearRampToValueAtTime(0.045, now + 0.004);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.048);
      osc.connect(filter);
      filter.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now);
      osc.stop(now + 0.052);
      return;
    }

    if (kind === "toggle") {
      // Crisp micro pop for theme/sound/pill toggles
      osc.type = "sine";
      osc.frequency.setValueAtTime(640, now);
      osc.frequency.exponentialRampToValueAtTime(860, now + 0.038);
      filter.frequency.setValueAtTime(2400, now);
      gain.gain.setValueAtTime(0.0001, now);
      gain.gain.linearRampToValueAtTime(0.04, now + 0.004);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.045);
      osc.connect(filter);
      filter.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now);
      osc.stop(now + 0.05);
      return;
    }

    if (kind === "success") {
      // Subtle two-note studio confirmation chime
      const notes = [587.33, 880]; // D5 -> A5
      notes.forEach((freq, idx) => {
        const o = ctx.createOscillator();
        const g = ctx.createGain();
        const t = now + idx * 0.055;
        o.type = "sine";
        o.frequency.setValueAtTime(freq, t);
        g.gain.setValueAtTime(0.0001, t);
        g.gain.linearRampToValueAtTime(0.036, t + 0.008);
        g.gain.exponentialRampToValueAtTime(0.0001, t + 0.14);
        o.connect(g);
        g.connect(ctx.destination);
        o.start(t);
        o.stop(t + 0.15);
      });
      return;
    }

    // Default: crisp minimal tactile button click
    osc.type = "sine";
    osc.frequency.setValueAtTime(760, now);
    osc.frequency.exponentialRampToValueAtTime(320, now + 0.032);
    filter.frequency.setValueAtTime(2200, now);
    gain.gain.setValueAtTime(0.0001, now);
    gain.gain.linearRampToValueAtTime(0.042, now + 0.003);
    gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.036);
    osc.connect(filter);
    filter.connect(gain);
    gain.connect(ctx.destination);
    osc.start(now);
    osc.stop(now + 0.04);
  } catch {
    // Ignore audio errors if browser blocks autoplay before gesture
  }
}

/**
 * Global delegated click listener so every interactive button / nav-item
 * gets a crisp, consistent micro-click without cluttering every onClick handler.
 */
export function installGlobalButtonSound(): () => void {
  const onPointerDown = (e: PointerEvent) => {
    if (!soundEnabled) return;
    const target = e.target as HTMLElement | null;
    if (!target) return;
    const clickable = target.closest("button, a.btn, [role='button']") as HTMLElement | null;
    if (!clickable || (clickable as HTMLButtonElement).disabled) return;
    if (clickable.dataset.sound === "none") return;
    if (clickable.classList.contains("nav-item")) {
      playUiSound("nav");
    } else if (clickable.dataset.sound === "toggle") {
      playUiSound("toggle");
    } else {
      playUiSound("click");
    }
  };
  window.addEventListener("pointerdown", onPointerDown, { passive: true });
  return () => window.removeEventListener("pointerdown", onPointerDown);
}

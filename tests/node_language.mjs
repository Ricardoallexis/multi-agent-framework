if (!("navigator" in globalThis)) {
  Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
}

Object.defineProperty(globalThis.navigator, "language", { get: () => "es-ES", configurable: true });
Object.defineProperty(globalThis.navigator, "languages", { get: () => ["es-ES"], configurable: true });

// Preact runs the effects of the page in the next frame. Node has no frames, and without them it waits 100 ms: 16 ms is a
// frame at 60 per second. The timers are taken here, so the scenes that replace them later neither hold nor count a frame.
const later = globalThis.setTimeout;
const forget = globalThis.clearTimeout;
globalThis.requestAnimationFrame ??= (draw) => later(() => draw(performance.now()), 16);
globalThis.cancelAnimationFrame ??= (id) => forget(id);

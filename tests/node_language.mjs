if (!("navigator" in globalThis)) {
  Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });
}

Object.defineProperty(globalThis.navigator, "language", { get: () => "es-ES", configurable: true });
Object.defineProperty(globalThis.navigator, "languages", { get: () => ["es-ES"], configurable: true });

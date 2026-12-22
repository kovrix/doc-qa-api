/// <reference types="vite/client" />

declare global {
  interface ImportMetaEnv {
    /** Адреса API, якщо фронтенд не на одному домені з ним. Без неї: /api у dev, той самий origin у збірці. */
    readonly VITE_API_URL?: string
  }
}

export {}

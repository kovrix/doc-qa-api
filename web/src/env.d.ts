/// <reference types="vite/client" />

declare global {
  interface ImportMetaEnv {
    /** Адреса API. За замовчуванням /api: у dev її пересилає проксі Vite. */
    readonly VITE_API_URL?: string
  }
}

export {}

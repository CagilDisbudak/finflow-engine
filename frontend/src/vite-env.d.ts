/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** API base path (default "/api/v1"). */
  readonly VITE_API_BASE_URL?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}

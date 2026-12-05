/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** API base path (default "/api/v1"). */
  readonly VITE_API_BASE_URL?: string
  /** "false" disables the pre-filled demo login. / "false" demo girişini kapatır. */
  readonly VITE_DEMO_LOGIN?: string
  /** Password of the seeded demo accounts (DEMO_USER_PASSWORD). / Demo hesap şifresi. */
  readonly VITE_DEMO_PASSWORD?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}

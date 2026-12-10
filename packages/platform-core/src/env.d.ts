/// <reference types="vite/client" />

/** Runtime config injected by the backend `/config.js`; LANGUAGE_SWITCH_ENABLED is an existing explicit override that the current backend does not inject. */
interface Window {
  __APP_CONFIG__?: {
    API_BASE?: string;
    INITIAL_ROUTE?: string;
    DEFAULT_LOCALE?: string;
    LANGUAGE_SWITCH_ENABLED?: boolean;
  };
}

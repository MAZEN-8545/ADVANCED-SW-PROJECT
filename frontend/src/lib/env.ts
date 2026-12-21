export interface AppEnv {
  apiBaseUrl: string;
  appName: string;
}

function readEnvValue(value: string | undefined): string {
  return (value ?? '').trim();
}

export const env: AppEnv = {
  // Empty string means same-origin requests. In development, Vite proxies the API
  // paths to VITE_DEV_API_PROXY_TARGET; in production a reverse proxy can serve both.
  apiBaseUrl: readEnvValue(import.meta.env.VITE_API_BASE_URL).replace(/\/+$/, ''),
  appName: 'PayLink',
};

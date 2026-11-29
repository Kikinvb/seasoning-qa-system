// Vite's base is shared by assets, API requests, downloads and embedded views.
export const apiUrl = (path: string) => import.meta.env.BASE_URL.replace(/\/$/, '') + '/api' + path

const API = import.meta.env.VITE_API_URL;
export const health = () => fetch(`${API}/health`).then((r) => r.json());

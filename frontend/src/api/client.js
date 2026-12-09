import axios from "axios";

export const API_BASE_URL =
  // VITE_API_BASE_URL wins; dev server -> local backend; production build served by the backend -> same origin.
  import.meta.env.VITE_API_BASE_URL || (import.meta.env.DEV ? "http://localhost:8000/api" : "/api");

const client = axios.create({
  baseURL: API_BASE_URL,
});

export default client;

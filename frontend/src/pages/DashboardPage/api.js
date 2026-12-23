import axios from "axios";
import { getLocalYMD, parsePodftToday } from "./helpers";

export const checkSystemHealth = async () => {
  try {
    const res = await axios.get("/api/v1/health", { timeout: 5000 });
    return res.data;
  } catch {
    return { api: "Offline", db: "Unknown" };
  }
};

export const fetchProfile = async () => {
  const { data } = await axios.get("/api/v1/profile");
  const isAdmin = data?.is_admin === true;
  return { username: data?.username || "", isAdmin, canMonitor: isAdmin || data?.department === "Back Office" };
};

export const fetchProblems = async () => {
  const res = await axios.get("/api/v1/problems");
  return Array.isArray(res.data) ? res.data : [];
};

export const fetchPodftToday = async () => {
  const day = getLocalYMD();
  const res = await axios.get(`/api/v1/podft/today?date=${encodeURIComponent(day)}`);
  return parsePodftToday(res.data);
};

export const fetchPodftTrades = async (dateStr) => {
  const day = dateStr || getLocalYMD();
  const res = await axios.get(`/api/v1/podft/trades?date=${encodeURIComponent(day)}`);
  const list = Array.isArray(res.data) ? res.data : res.data?.trades;
  return Array.isArray(list) ? list : [];
};

/** Новые аномалии бота: последние записи, всего и сколько из них критичных. */
export const fetchAlerts = async () => {
  const [last, critical] = await Promise.all([
    axios.get("/api/v1/tm/alerts", { params: { status: "new", limit: 6 } }),
    axios.get("/api/v1/tm/alerts", { params: { status: "new", severity: "critical", limit: 1 } }),
  ]);
  return { items: last.data.items || [], total: last.data.total || 0, critical: critical.data.total || 0 };
};

export const fetchMonitor = async () => (await axios.get("/api/v1/tm/overview")).data;
export const fetchMargin  = async () => (await axios.get("/api/v1/hrp/overview")).data;
export const fetchExports = async () => (await axios.get("/api/v1/trade-exports")).data;

export const saveProblemApi = async (mode, id, title, description) => {
  if (mode === "create") {
    await axios.post("/api/v1/problems", { title, description });
  } else if (mode === "edit" && id != null) {
    await axios.put(`/api/v1/problems/${id}`, { title, description });
  }
};

export const deleteProblemApi = async (id) => {
  await axios.delete(`/api/v1/problems/${id}`);
};

import { api } from "../../api";

export const getOverview  = ()        => api.get("/hrp/overview");
export const getHistory   = (hours)   => api.get("/hrp/history", { params: { hours } });
export const getPermitted = ()        => api.get("/hrp/permitted");
export const refresh      = ()        => api.post("/hrp/refresh");
export const saveSettings = (patch)   => api.put("/hrp/settings", patch);
export const setEnabled   = (enabled) => api.post("/hrp/enabled", { enabled });
export const testTelegram = (chatId)  => api.post("/hrp/test-telegram", { chat_id: chatId || null });

import { api } from "../../api";

const clean = (p) => Object.fromEntries(Object.entries(p || {}).filter(([, v]) => v !== "" && v != null));

export const getOverview    = ()          => api.get("/tm/overview");
export const saveSettings   = (patch)     => api.put("/tm/settings", patch);
export const setEnabled     = (enabled)   => api.post("/tm/enabled", { enabled });
export const testTelegram   = (chatId)    => api.post("/tm/test-telegram", { chat_id: chatId || null });

export const listExcluded   = ()          => api.get("/tm/excluded");
export const addExcluded    = (ids, comment) => api.post("/tm/excluded", { account_ids: ids, comment: comment || null });
export const removeExcluded = (id)        => api.delete(`/tm/excluded/${id}`);
export const searchAccounts = (q)         => api.get("/tm/accounts", { params: clean({ q }) });

export const listAlerts     = (f)         => api.get("/tm/alerts", { params: clean(f) });
export const setAlertStatus = (id, status) => api.patch(`/tm/alerts/${id}`, { status });

export const startRun       = (from, to, notify) => api.post("/tm/runs", { from, to, notify });
export const listRuns       = (limit = 30) => api.get("/tm/runs", { params: { limit } });
export const getRun         = (id)        => api.get(`/tm/runs/${id}`);
export const downloadReport = (id)        => api.get(`/tm/runs/${id}/report`, { responseType: "blob" });
export const deleteRuns     = (ids)       => api.post("/tm/runs/delete", { ids });

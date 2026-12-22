import { apiRequest, API_BASE_URL } from './client';

export const resultApi = {
  getMyResults: (options = {}) => apiRequest('/results/me', options),

  getMyGroupResults: (academicYear = null) => {
    const params = academicYear && academicYear !== 'ALL' ? `?academic_year=${encodeURIComponent(academicYear)}` : '';
    return apiRequest(`/results/me/group-results${params}`);
  },

  getMyResultDetail: (entryId) => apiRequest(`/results/me/entry/${entryId}`),

  getStaffOverview: ({ academicYear, status, search } = {}) => {
    const qs = new URLSearchParams();
    if (academicYear && academicYear !== 'ALL') qs.set('academic_year', academicYear);
    if (status && status !== 'ALL') qs.set('status', status);
    if (search && search.trim()) qs.set('search', search.trim());
    const queryStr = qs.toString();
    return apiRequest(`/results/staff/overview${queryStr ? `?${queryStr}` : ''}`);
  },

  getRoundGroupResults: (workspaceId, roundId) =>
    apiRequest(`/results/workspace/${workspaceId}/rounds/${roundId}/groups`),

  configureRoundComponents: (workspaceId, roundId, components) =>
    apiRequest(`/results/workspace/${workspaceId}/rounds/${roundId}/components`, {
      method: 'PUT',
      body: { components },
    }),

  saveRoundMarks: (workspaceId, roundId, entries) =>
    apiRequest(`/results/workspace/${workspaceId}/rounds/${roundId}/marks`, {
      method: 'PUT',
      body: { entries },
    }),

  importRoundMarksCsv: async (workspaceId, roundId, file) => {
    const token = localStorage.getItem('nexavault_jwt_token');
    const formData = new FormData();
    formData.append('file', file);
    const response = await fetch(`${API_BASE_URL}/results/workspace/${workspaceId}/rounds/${roundId}/import-csv`, {
      method: 'POST',
      headers: {
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: formData,
    });
    const json = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(json.detail || 'Failed to import CSV marks.');
    }
    return json;
  },

  submitRoundForReview: (workspaceId, roundId, notes = null) =>
    apiRequest(`/results/workspace/${workspaceId}/rounds/${roundId}/submit-review`, {
      method: 'POST',
      body: { notes },
    }),

  returnRoundForRevision: (workspaceId, roundId, notes = null) =>
    apiRequest(`/results/workspace/${workspaceId}/rounds/${roundId}/return-revision`, {
      method: 'POST',
      body: { notes },
    }),

  approveRoundResults: (workspaceId, roundId, notes = null) =>
    apiRequest(`/results/workspace/${workspaceId}/rounds/${roundId}/approve`, {
      method: 'POST',
      body: { notes },
    }),

  correctScore: (resultEntryId, data) =>
    apiRequest(`/results/${resultEntryId}/correct`, { method: 'PATCH', body: data }),

  /**
   * Fetches the complete workspace results ledger including dynamic review rounds,
   * all enrolled groups, and individual student scores.
   */
  getWorkspaceResults: (workspaceId) =>
    apiRequest(`/results/workspace/${workspaceId}`),

  /**
   * Publishes/releases all evaluated student marks for a specific review round in a workspace.
   */
  publishRoundResults: (workspaceId, roundId, { confirm = true, idempotencyKey = null } = {}) =>
    apiRequest(`/results/workspace/${workspaceId}/rounds/${roundId}/publish`, {
      method: 'POST',
      body: { confirm, ...(idempotencyKey ? { idempotency_key: idempotencyKey } : {}) },
    }),

  /**
   * Publishes/releases all approved student marks across all rounds for a workspace.
   */
  publishWorkspaceResults: (workspaceId, { confirm = true, idempotencyKey = null } = {}) =>
    apiRequest(`/results/workspace/${workspaceId}/publish`, {
      method: 'POST',
      body: { confirm, ...(idempotencyKey ? { idempotency_key: idempotencyKey } : {}) },
    }),

  /**
   * Initiates direct download of the workspace-wide results CSV file.
   */
  exportWorkspaceResultsCsv: async (workspaceId) => {
    const token = localStorage.getItem('nexavault_jwt_token');
    const url = `${API_BASE_URL}/results/workspace/${workspaceId}/export-csv`;

    const response = await fetch(url, {
      method: 'GET',
      headers: {
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
    });

    if (!response.ok) {
      let errorMsg = 'Failed to download workspace results CSV.';
      try {
        const errJson = await response.json();
        if (errJson.detail) errorMsg = errJson.detail;
      } catch {
        // ignore
      }
      throw new Error(errorMsg);
    }

    // Extract filename from Content-Disposition header if available
    let filename = `NexaVault_Results_${workspaceId}.csv`;
    const disposition = response.headers.get('content-disposition');
    if (disposition && disposition.includes('filename=')) {
      const match = disposition.match(/filename="?([^"]+)"?/);
      if (match && match[1]) {
        filename = match[1];
      }
    }

    const blob = await response.blob();
    const downloadUrl = window.URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = downloadUrl;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    window.URL.revokeObjectURL(downloadUrl);
    return filename;
  },
};

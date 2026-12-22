import { apiRequest, appendPaginationParams, unwrapItems } from './client';

export const groupApi = {
  getMyGroup: (workspaceId = null) =>
    apiRequest(`/groups/me${workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : ''}`),
  getMyGroups: (pagination = {}) => {
    const q = appendPaginationParams(new URLSearchParams(), pagination).toString();
    return apiRequest(`/groups/my-workspaces${q ? `?${q}` : ''}`).then(unwrapItems);
  },
  getGroup: (id) => apiRequest(`/groups/${id}`),
  createGroup: (name, code = null, workspaceId = null) =>
    apiRequest('/groups/', {
      method: 'POST',
      body: { name, ...(code ? { code } : {}), ...(workspaceId ? { workspace_id: workspaceId } : {}) },
    }),
  joinGroup: (code, workspaceId = null) =>
    apiRequest('/groups/join', {
      method: 'POST',
      body: { code, ...(workspaceId ? { workspace_id: workspaceId } : {}) },
    }),
  changeCode: (id, code = null) =>
    apiRequest(`/groups/${id}/code`, {
      method: 'PATCH',
      body: { ...(code ? { code } : {}) },
    }),
  leaveGroup: (id) =>
    apiRequest(`/groups/${id}/leave`, {
      method: 'POST',
    }),
  enrollWorkspace: (id, workspaceId) =>
    apiRequest(`/groups/${id}/enroll`, {
      method: 'POST',
      body: { workspace_id: workspaceId },
    }),
  getStaffGroups: (workspaceId = null, pagination = {}) => {
    const q = appendPaginationParams(new URLSearchParams(), pagination);
    if (workspaceId) q.set('workspace_id', workspaceId);
    const qs = q.toString();
    return apiRequest(`/groups/staff/oversight${qs ? `?${qs}` : ''}`).then(unwrapItems);
  },
  getStaffGroupDetail: (groupId) =>
    apiRequest(`/groups/${groupId}/oversight`),
  getAnnouncements: (groupId, pagination = {}) => {
    const qs = appendPaginationParams(new URLSearchParams(), pagination).toString();
    return apiRequest(`/groups/${groupId}/announcements${qs ? `?${qs}` : ''}`).then(unwrapItems);
  },
  postAnnouncement: (groupId, payload) =>
    apiRequest(`/groups/${groupId}/announcements`, {
      method: 'POST',
      body: payload,
    }),
};

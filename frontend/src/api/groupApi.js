import { apiRequest } from './client';

export const groupApi = {
  getMyGroup: (workspaceId = null) =>
    apiRequest(`/groups/me${workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : ''}`),
  getMyGroups: () => apiRequest('/groups/my-workspaces'),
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
  getStaffGroups: (workspaceId = null) =>
    apiRequest(`/groups/staff/oversight${workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : ''}`),
  getStaffGroupDetail: (groupId) =>
    apiRequest(`/groups/${groupId}/oversight`),
  getAnnouncements: (groupId) =>
    apiRequest(`/groups/${groupId}/announcements`),
  postAnnouncement: (groupId, payload) =>
    apiRequest(`/groups/${groupId}/announcements`, {
      method: 'POST',
      body: payload,
    }),
};

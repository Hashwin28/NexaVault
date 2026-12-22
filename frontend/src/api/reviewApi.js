import { apiRequest, appendPaginationParams, unwrapItems } from './client';

export const reviewApi = {
  getQueue: (statusFilter, pagination = {}) => {
    const q = appendPaginationParams(new URLSearchParams(), pagination);
    if (statusFilter) q.set('status_filter', statusFilter);
    const qs = q.toString();
    return apiRequest(`/reviews/queue${qs ? `?${qs}` : ''}`).then(unwrapItems);
  },
  getQueuePage: (statusFilter, pagination = {}) => {
    const q = appendPaginationParams(new URLSearchParams(), pagination);
    if (statusFilter) q.set('status_filter', statusFilter);
    const qs = q.toString();
    return apiRequest(`/reviews/queue${qs ? `?${qs}` : ''}`);
  },
  claimSubmission: (versionId) => apiRequest(`/reviews/${versionId}/claim`, { method: 'POST' }),
  releaseClaim: (versionId) => apiRequest(`/reviews/${versionId}/release-claim`, { method: 'POST' }),
  evaluateSubmission: (versionId, data) => 
    apiRequest(`/reviews/${versionId}/evaluate`, { method: 'POST', body: data }),
  releaseResults: (versionId) => apiRequest(`/reviews/${versionId}/release-results`, { method: 'POST' }),
};

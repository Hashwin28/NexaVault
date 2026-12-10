import React, { useState, useEffect } from 'react';
import { groupApi } from '../../api/groupApi';

export const GroupAnnouncementsPanel = ({ groupId, groupName, isFaculty = false }) => {
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const [mode, setMode] = useState(isFaculty ? 'ANNOUNCEMENT' : 'MESSAGE');
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [sending, setSending] = useState(false);

  const loadAnnouncements = async () => {
    if (!groupId) return;
    setLoading(true);
    setError(null);
    try {
      const data = await groupApi.getAnnouncements(groupId);
      setItems(data || []);
    } catch (err) {
      setError(err.message || 'Failed to load group announcements.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadAnnouncements();
  }, [groupId]);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!content.trim()) return;

    setSending(true);
    setError(null);
    try {
      const payload = {
        message_type: isFaculty ? mode : 'MESSAGE',
        content: content.trim(),
        ...(isFaculty && mode === 'ANNOUNCEMENT' && title.trim() ? { title: title.trim() } : {}),
      };
      const created = await groupApi.postAnnouncement(groupId, payload);
      setItems((prev) => [...prev, created]);
      setTitle('');
      setContent('');
    } catch (err) {
      setError(err.message || 'Failed to send message.');
    } finally {
      setSending(false);
    }
  };

  return (
    <div className="bg-[#11181C] border border-[#1B262E] rounded-xl p-5 space-y-4">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-b border-[#1B262E] pb-3">
        <div>
          <h4 className="text-sm font-bold text-slate-100 font-sans">
            {groupName ? `${groupName} — Announcements & Messages` : 'Group Announcements & Messages'}
          </h4>
          <p className="text-[11px] text-slate-400 font-sans mt-0.5">
            {isFaculty
              ? 'Send targeted announcements to this group or message its members directly.'
              : 'Private channel between your group members and course faculty.'}
          </p>
        </div>
        <button
          type="button"
          onClick={loadAnnouncements}
          className="px-2.5 py-1 bg-[#0B0F12] hover:bg-[#1B262E] text-slate-300 text-[11px] font-mono rounded border border-[#1B262E] self-start sm:self-auto"
        >
          Refresh
        </button>
      </div>

      {error && (
        <div className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/20 text-rose-300 text-xs">
          {error}
        </div>
      )}

      {/* Feed */}
      {loading ? (
        <div className="py-8 text-center text-xs font-mono text-slate-400">
          Loading group channel...
        </div>
      ) : items.length === 0 ? (
        <div className="py-8 text-center border border-dashed border-[#1B262E] rounded-lg bg-[#0B0F12]/60 text-xs text-slate-500">
          {isFaculty
            ? 'No announcements or messages for this group yet. Post one below.'
            : 'No faculty announcements or messages yet. Send a message to your faculty below.'}
        </div>
      ) : (
        <div className="space-y-3 max-h-80 overflow-y-auto pr-1">
          {items.map((item) => {
            const isAnnouncement = item.message_type === 'ANNOUNCEMENT';
            const isStaffAuthor = ['staff', 'teacher', 'superadmin'].includes(
              (item.author_role || '').toLowerCase()
            );

            return (
              <div
                key={item.id}
                className={`p-3.5 rounded-lg border text-xs space-y-1.5 ${
                  isAnnouncement
                    ? 'bg-amber-500/10 border-amber-500/30'
                    : isStaffAuthor
                    ? 'bg-teal-500/10 border-teal-500/25'
                    : 'bg-[#0B0F12] border-[#1B262E]'
                }`}
              >
                <div className="flex items-center justify-between gap-2 flex-wrap">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span
                      className={`text-[10px] font-mono font-semibold px-2 py-0.5 rounded border uppercase ${
                        isAnnouncement
                          ? 'bg-amber-500/20 text-amber-300 border-amber-500/40'
                          : isStaffAuthor
                          ? 'bg-teal-500/20 text-teal-300 border-teal-500/30'
                          : 'bg-slate-800 text-slate-300 border-slate-700'
                      }`}
                    >
                      {isAnnouncement ? 'Announcement' : isStaffAuthor ? 'Faculty' : 'Student'}
                    </span>
                    <span className="font-semibold text-slate-200">{item.author_name}</span>
                  </div>
                  <span className="text-[10px] font-mono text-slate-500">
                    {new Date(item.created_at).toLocaleString()}
                  </span>
                </div>

                {item.title && (
                  <div className="font-bold text-amber-200 text-xs pt-0.5">{item.title}</div>
                )}

                <p className="text-slate-200 leading-relaxed whitespace-pre-line">{item.content}</p>
              </div>
            );
          })}
        </div>
      )}

      {/* Composer */}
      <form onSubmit={handleSubmit} className="space-y-3 pt-3 border-t border-[#1B262E]">
        {isFaculty && (
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setMode('ANNOUNCEMENT')}
              className={`px-3 py-1 rounded text-[11px] font-mono border transition-all ${
                mode === 'ANNOUNCEMENT'
                  ? 'bg-amber-500/20 text-amber-300 border-amber-500/40'
                  : 'bg-[#0B0F12] text-slate-400 border-[#1B262E] hover:text-slate-200'
              }`}
            >
              Announcement
            </button>
            <button
              type="button"
              onClick={() => setMode('MESSAGE')}
              className={`px-3 py-1 rounded text-[11px] font-mono border transition-all ${
                mode === 'MESSAGE'
                  ? 'bg-teal-500/20 text-teal-300 border-teal-500/40'
                  : 'bg-[#0B0F12] text-slate-400 border-[#1B262E] hover:text-slate-200'
              }`}
            >
              Message / Reply
            </button>
          </div>
        )}

        {isFaculty && mode === 'ANNOUNCEMENT' && (
          <input
            type="text"
            placeholder="Announcement subject (optional)"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            maxLength={200}
            disabled={sending}
            className="w-full px-3 py-2 bg-[#0B0F12] border border-[#1B262E] rounded-lg text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-amber-500/50"
          />
        )}

        <div className="flex flex-col sm:flex-row gap-2">
          <textarea
            rows={2}
            placeholder={
              isFaculty
                ? mode === 'ANNOUNCEMENT'
                  ? `Write an announcement for ${groupName || 'this group'}...`
                  : `Send a message to ${groupName || 'this group'}...`
                : 'Message your faculty...'
            }
            value={content}
            onChange={(e) => setContent(e.target.value)}
            disabled={sending}
            className="flex-1 px-3 py-2 bg-[#0B0F12] border border-[#1B262E] rounded-lg text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:border-teal-500"
          />
          <button
            type="submit"
            disabled={sending || !content.trim()}
            className={`px-4 py-2 rounded-lg text-xs font-bold transition-all self-end sm:self-stretch disabled:opacity-50 ${
              isFaculty && mode === 'ANNOUNCEMENT'
                ? 'bg-amber-500 hover:bg-amber-400 text-slate-950'
                : 'bg-teal-500 hover:bg-teal-400 text-slate-950'
            }`}
          >
            {sending
              ? 'Sending...'
              : isFaculty && mode === 'ANNOUNCEMENT'
              ? 'Send Announcement'
              : 'Send Message'}
          </button>
        </div>
      </form>
    </div>
  );
};

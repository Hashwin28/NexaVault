export const RESEARCH_FLAG_OPTIONS = [
  {
    value: 'CONFERENCE_PAPER',
    label: 'Conference Paper',
    badgeClass: 'bg-indigo-500/15 text-indigo-300 border-indigo-500/30',
  },
  {
    value: 'JOURNAL_PAPER',
    label: 'Journal Paper',
    badgeClass: 'bg-violet-500/15 text-violet-300 border-violet-500/30',
  },
  {
    value: 'PATENT',
    label: 'Patent',
    badgeClass: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  },
];

export const getResearchFlagMeta = (flag) => {
  if (!flag) return null;
  return RESEARCH_FLAG_OPTIONS.find((opt) => opt.value === flag) || null;
};

import React, { useMemo, useState } from 'react';

/**
 * Computes a clean, human-readable integer ceiling and step ticks for the Y-axis.
 */
function computeYAxisScale(maxValue) {
  const safeMax = Math.max(1, Number(maxValue) || 0);
  const targetTicks = 5;
  const rawStep = safeMax / targetTicks;
  const magnitude = Math.pow(10, Math.floor(Math.log10(rawStep)));
  const normalized = rawStep / magnitude;

  let stepFactor = 1;
  if (normalized > 5) stepFactor = 10;
  else if (normalized > 2) stepFactor = 5;
  else if (normalized > 1) stepFactor = 2;

  const step = Math.max(1, Math.ceil(stepFactor * magnitude));
  const yMax = Math.max(step, Math.ceil(safeMax / step) * step);

  const ticks = [];
  for (let v = 0; v <= yMax; v += step) {
    ticks.push(v);
  }
  return { yMax, ticks };
}

function truncateLabel(label, maxLen = 14) {
  if (!label) return 'Unknown';
  if (label.length <= maxLen) return label;
  return `${label.slice(0, maxLen - 1)}…`;
}

/**
 * Responsive Vertical Bar Chart visualizing commit distribution across repository contributors.
 * Supports arbitrary contributor counts with horizontal scroll and angled X-axis labels when dense.
 */
export const CommitDistributionChart = ({ contributors = [] }) => {
  const [hoveredKey, setHoveredKey] = useState(null);

  const maxCommits = useMemo(() => {
    if (!contributors.length) return 0;
    return Math.max(...contributors.map((c) => Number(c.commit_count) || 0));
  }, [contributors]);

  const { yMax, ticks } = useMemo(() => computeYAxisScale(maxCommits), [maxCommits]);

  const hoveredContributor = useMemo(
    () => contributors.find((c) => c.contributor_key === hoveredKey) || null,
    [contributors, hoveredKey]
  );

  if (!contributors.length) {
    return null;
  }

  const manyContributors = contributors.length > 6;
  const veryManyContributors = contributors.length > 10;

  // Dynamic SVG geometry so bars and X-axis names always remain legible
  const slotWidth = veryManyContributors ? 76 : manyContributors ? 92 : 110;
  const marginLeft = 52;
  const marginRight = 24;
  const marginTop = 28;
  const marginBottom = manyContributors ? 92 : 60;
  const plotHeight = 230;

  const minChartWidth = 640;
  const computedPlotWidth = Math.max(minChartWidth - marginLeft - marginRight, contributors.length * slotWidth);
  const svgWidth = marginLeft + computedPlotWidth + marginRight;
  const svgHeight = marginTop + plotHeight + marginBottom;

  const barWidth = Math.min(48, Math.max(24, Math.floor(slotWidth * 0.52)));

  return (
    <div className="space-y-3" data-testid="commit-distribution-chart">
      {/* Legend & Active Tooltip Summary */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-4 flex-wrap">
          <span className="inline-flex items-center gap-1.5 text-slate-300 font-sans">
            <span className="w-3 h-3 rounded-sm bg-teal-400 inline-block" />
            Verified Team Member
          </span>
          <span className="inline-flex items-center gap-1.5 text-slate-300 font-sans">
            <span className="w-3 h-3 rounded-sm bg-amber-400 inline-block" />
            Unmapped GitHub Contributor
          </span>
        </div>

        <div className="min-h-[20px] text-[11px] font-mono text-slate-400">
          {hoveredContributor ? (
            <span className="text-slate-200">
              <strong className={hoveredContributor.is_mapped ? 'text-teal-300' : 'text-amber-300'}>
                {hoveredContributor.display_name}
              </strong>
              {hoveredContributor.github_login && ` (@${hoveredContributor.github_login})`}
              {' — '}
              <strong className="text-white">{hoveredContributor.commit_count}</strong>{' '}
              {hoveredContributor.commit_count === 1 ? 'commit' : 'commits'} ({hoveredContributor.percentage}%)
              {!hoveredContributor.is_mapped && ' • Unmapped'}
            </span>
          ) : (
            <span>Hover or focus a bar to inspect contributor details</span>
          )}
        </div>
      </div>

      {/* Responsive Scrollable Chart Container */}
      <div className="w-full overflow-x-auto bg-[#0B0F12] border border-[#1B262E] rounded-xl p-3 sm:p-4">
        <svg
          role="img"
          aria-label="GitHub commit distribution vertical bar chart"
          viewBox={`0 0 ${svgWidth} ${svgHeight}`}
          className="h-auto block"
          style={{
            width: contributors.length > 7 ? `${svgWidth}px` : '100%',
            minWidth: contributors.length > 7 ? `${svgWidth}px` : '480px',
          }}
        >
          <defs>
            <linearGradient id="nexaBarMapped" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#2DD4BF" />
              <stop offset="100%" stopColor="#0D9488" />
            </linearGradient>
            <linearGradient id="nexaBarUnmapped" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#FBBF24" />
              <stop offset="100%" stopColor="#D97706" />
            </linearGradient>
          </defs>

          {/* Y-Axis Label */}
          <text
            x={14}
            y={marginTop + plotHeight / 2}
            transform={`rotate(-90, 14, ${marginTop + plotHeight / 2})`}
            textAnchor="middle"
            fill="var(--chart-text-muted)"
            fontSize="11"
            fontFamily="var(--font-mono)"
          >
            Total Commits
          </text>

          {/* Horizontal Gridlines & Y-Axis Ticks */}
          {ticks.map((tickVal) => {
            const y = marginTop + plotHeight - (tickVal / yMax) * plotHeight;
            return (
              <g key={`tick-${tickVal}`}>
                <line
                  x1={marginLeft}
                  y1={y}
                  x2={marginLeft + computedPlotWidth}
                  y2={y}
                  stroke={tickVal === 0 ? 'var(--chart-axis)' : 'var(--chart-grid)'}
                  strokeDasharray={tickVal === 0 ? undefined : '4 4'}
                  strokeWidth={1}
                />
                <text
                  x={marginLeft - 10}
                  y={y + 4}
                  textAnchor="end"
                  fill="var(--chart-text-muted)"
                  fontSize="11"
                  fontFamily="var(--font-mono)"
                >
                  {tickVal}
                </text>
              </g>
            );
          })}

          {/* Y-Axis Baseline */}
          <line
            x1={marginLeft}
            y1={marginTop}
            x2={marginLeft}
            y2={marginTop + plotHeight}
            stroke="var(--chart-axis)"
            strokeWidth={1}
          />

          {/* Contributor Vertical Bars */}
          {contributors.map((contrib, idx) => {
            const slotCenter = marginLeft + ((idx + 0.5) * computedPlotWidth) / contributors.length;
            const barX = slotCenter - barWidth / 2;
            const count = Number(contrib.commit_count) || 0;
            const rawBarHeight = (count / yMax) * plotHeight;
            const barHeight = count > 0 ? Math.max(4, rawBarHeight) : 0;
            const barY = marginTop + plotHeight - barHeight;
            const isHovered = hoveredKey === contrib.contributor_key;
            const labelX = slotCenter;
            const labelY = marginTop + plotHeight + 18;
            const shortName = truncateLabel(contrib.display_name, manyContributors ? 15 : 18);

            return (
              <g
                key={contrib.contributor_key}
                data-testid={`contributor-bar-${idx}`}
                tabIndex={0}
                className="cursor-pointer outline-none"
                onMouseEnter={() => setHoveredKey(contrib.contributor_key)}
                onMouseLeave={() => setHoveredKey(null)}
                onFocus={() => setHoveredKey(contrib.contributor_key)}
                onBlur={() => setHoveredKey(null)}
              >
                <title>
                  {`${contrib.display_name}${contrib.github_login ? ` (@${contrib.github_login})` : ''}: ${count} commits (${contrib.percentage}%)${contrib.is_mapped ? ' [Verified Team Member]' : ' [Unmapped Contributor]'}`}
                </title>

                {/* Subtle hover column highlight */}
                {isHovered && (
                  <rect
                    x={barX - 6}
                    y={marginTop}
                    width={barWidth + 12}
                    height={plotHeight}
                    rx={6}
                    fill="var(--chart-hover-bg)"
                  />
                )}

                {/* Vertical Bar */}
                <rect
                  x={barX}
                  y={barY}
                  width={barWidth}
                  height={barHeight}
                  rx={5}
                  fill={contrib.is_mapped ? 'url(#nexaBarMapped)' : 'url(#nexaBarUnmapped)'}
                  opacity={hoveredKey && !isHovered ? 0.65 : 1}
                  stroke={isHovered ? 'var(--chart-hover-stroke)' : 'transparent'}
                  strokeWidth={isHovered ? 1.5 : 0}
                />

                {/* Exact Commit Count Above Bar */}
                <text
                  x={slotCenter}
                  y={Math.max(14, barY - 7)}
                  textAnchor="middle"
                  fill={contrib.is_mapped ? 'var(--accent)' : '#D97706'}
                  fontSize="12"
                  fontWeight="700"
                  fontFamily="var(--font-mono)"
                >
                  {count}
                </text>

                {/* X-Axis Contributor Label */}
                {manyContributors ? (
                  <text
                    x={labelX}
                    y={labelY}
                    textAnchor="end"
                    transform={`rotate(-32, ${labelX}, ${labelY})`}
                    fill={isHovered ? 'var(--text-primary)' : 'var(--chart-text)'}
                    fontSize="11"
                    fontFamily="var(--font-sans)"
                  >
                    {shortName}
                  </text>
                ) : (
                  <text
                    x={labelX}
                    y={labelY}
                    textAnchor="middle"
                    fill={isHovered ? 'var(--text-primary)' : 'var(--chart-text)'}
                    fontSize="11"
                    fontFamily="var(--font-sans)"
                  >
                    {shortName}
                  </text>
                )}

                {/* Sub-label (@github_login or Unmapped tag) when space permits */}
                {!manyContributors && (
                  <text
                    x={labelX}
                    y={labelY + 15}
                    textAnchor="middle"
                    fill={contrib.is_mapped ? 'var(--accent)' : '#D97706'}
                    fontSize="9.5"
                    fontFamily="var(--font-mono)"
                  >
                    {contrib.is_mapped
                      ? (contrib.github_login ? `@${truncateLabel(contrib.github_login, 14)}` : 'Verified')
                      : 'Unmapped'}
                  </text>
                )}
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
};

export default CommitDistributionChart;

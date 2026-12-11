import React from 'react';
import { NexaLogo } from '../../components/layout/NexaLogo';

function BuildingBackdrop() {
  return (
    <div className="absolute inset-0 overflow-hidden pointer-events-none select-none" aria-hidden="true">
      {/* Subtle architectural grid lines */}
      <div
        className="absolute inset-0"
        style={{
          backgroundSize: '48px 48px',
          backgroundImage:
            'linear-gradient(to right, rgba(255, 255, 255, 0.024) 1px, transparent 1px), linear-gradient(to bottom, rgba(255, 255, 255, 0.024) 1px, transparent 1px)',
        }}
      />

      {/* Minimal oversized circular geometric outlines and restrained axis lines */}
      <svg className="absolute inset-0 w-full h-full" xmlns="http://www.w3.org/2000/svg">
        <circle
          cx="0%"
          cy="0%"
          r="14%"
          fill="none"
          stroke="rgba(45, 212, 191, 0.22)"
          strokeWidth="1"
        />
        <circle
          cx="82%"
          cy="94%"
          r="34%"
          fill="none"
          stroke="rgba(45, 212, 191, 0.12)"
          strokeWidth="1"
        />
        <line x1="74%" y1="0" x2="74%" y2="100%" stroke="rgba(255, 255, 255, 0.03)" strokeWidth="1" />
        <line x1="0" y1="18%" x2="100%" y2="18%" stroke="rgba(255, 255, 255, 0.025)" strokeWidth="1" />
      </svg>
    </div>
  );
}

export const BuildingPage = () => {
  return (
    <div
      className="min-h-screen w-full flex flex-col relative overflow-hidden font-sans"
      style={{
        backgroundColor: '#070B0D',
        color: '#F3F4F6',
      }}
    >
      <BuildingBackdrop />

      {/* Header */}
      <header className="relative z-10 w-full border-b border-white/[0.08]">
        <div className="w-full max-w-7xl mx-auto px-5 sm:px-10 py-4 sm:py-5 flex items-center justify-between sm:grid sm:grid-cols-[1fr_auto_1fr] gap-4">
          <div className="hidden sm:block" aria-hidden="true" />

          <div className="sm:justify-self-center">
            <NexaLogo size="md" forceDark />
          </div>

          <div
            role="status"
            aria-label="Application status: Building"
            className="sm:justify-self-end inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full border text-[11px] font-mono uppercase tracking-[0.18em] shrink-0"
            style={{
              backgroundColor: '#0B1417',
              borderColor: 'rgba(45, 212, 191, 0.35)',
              color: '#CBD5E1',
            }}
          >
            <span
              className="w-2 h-2 rounded-full"
              style={{ backgroundColor: '#2DD4BF' }}
              aria-hidden="true"
            />
            <span>BUILDING</span>
          </div>
        </div>
      </header>

      {/* Main Centered Hero */}
      <main className="relative z-10 flex-1 flex items-center justify-center px-6 py-16 sm:py-24">
        <div className="max-w-3xl mx-auto text-center">
          <div className="flex items-center justify-center gap-3 sm:gap-4 mb-7 sm:mb-8">
            <span
              className="h-px w-7 sm:w-11"
              style={{ backgroundColor: 'rgba(45, 212, 191, 0.45)' }}
              aria-hidden="true"
            />
            <span
              className="text-[11px] sm:text-xs font-mono uppercase tracking-[0.26em]"
              style={{ color: '#94A3B8' }}
            >
              CURRENTLY IN DEVELOPMENT
            </span>
            <span
              className="h-px w-7 sm:w-11"
              style={{ backgroundColor: 'rgba(45, 212, 191, 0.45)' }}
              aria-hidden="true"
            />
          </div>

          <h1
            className="font-display font-normal text-[40px] sm:text-[62px] lg:text-[72px] leading-[1.06] tracking-[-0.02em]"
            style={{ color: '#F3F4F6' }}
          >
            Something Significant
            <br />
            Is Taking <span style={{ color: '#2DD4BF' }}>Shape.</span>
          </h1>

          <p
            className="mt-6 sm:mt-8 text-sm sm:text-[16px] leading-[1.7] max-w-xl mx-auto font-sans"
            style={{ color: '#94A3B8' }}
          >
            NexaVault is being engineered to bring teams, projects, collaboration, and academic workflows into one unified workspace. We&apos;re working behind the scenes to get everything ready.
          </p>
        </div>
      </main>
    </div>
  );
};

export default BuildingPage;

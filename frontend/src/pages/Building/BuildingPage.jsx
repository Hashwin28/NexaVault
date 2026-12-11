import React from 'react';
import { NexaLogo } from '../../components/layout/NexaLogo';
import { HeroVaultGraphic } from '../../components/layout/HeroVaultGraphic';

export const BuildingPage = () => {
  return (
    <div className="min-h-screen w-full bg-[#080C0E] text-[#ECF1F4] flex flex-col justify-between relative overflow-hidden font-sans">
      <HeroVaultGraphic />

      <div className="relative z-10 w-full max-w-5xl mx-auto px-6 lg:px-8 py-8 flex-1 flex flex-col justify-between">
        {/* Top Header */}
        <header className="flex items-center justify-between w-full pb-5 border-b border-[#1B262E]">
          <NexaLogo size="md" />
          <div
            role="status"
            aria-label="Application status: Building"
            className="inline-flex items-center gap-2 px-2.5 py-1 rounded bg-[#11181C] border border-[#1B262E] text-xs font-mono text-amber-400 tracking-wider"
          >
            <span className="w-1.5 h-1.5 rounded-full bg-amber-400" />
            <span>BUILDING</span>
          </div>
        </header>

        {/* Centered Editorial Notice */}
        <main className="my-auto py-16 sm:py-20">
          <div className="max-w-2xl bg-[#11181C] border border-[#1B262E] rounded-lg p-8 sm:p-10 space-y-5">
            <div className="inline-flex items-center gap-2 px-2.5 py-1 rounded bg-[#0B0F12] border border-[#1B262E] text-[11px] font-mono text-teal-400 uppercase tracking-wider">
              Maintenance &amp; Development
            </div>

            <h1 className="font-display text-4xl sm:text-5xl font-normal tracking-tight text-white leading-[1.08]">
              We&apos;re Building Something Better.
            </h1>

            <p className="text-sm sm:text-base text-slate-400 leading-relaxed max-w-xl">
              NexaVault is currently under active development. Sign-in, registration, and workspace portals are temporarily offline and will be available soon.
            </p>

            <div className="pt-4 border-t border-[#1B262E] flex flex-wrap items-center gap-x-6 gap-y-2 text-xs font-mono text-slate-500">
              <span>Access Temporarily Paused</span>
              <span aria-hidden="true">•</span>
              <span>Existing Data Preserved</span>
            </div>
          </div>
        </main>

        {/* Footer */}
        <footer className="py-4 text-xs font-mono text-slate-600 flex flex-col sm:flex-row justify-between items-center border-t border-[#1B262E] gap-2">
          <p>© 2026 NexaVault Academic Platform.</p>
          <div className="flex items-center gap-4 text-slate-500">
            <span>Status: Building</span>
            <span>•</span>
            <span>Institutional Access</span>
          </div>
        </footer>
      </div>
    </div>
  );
};

export default BuildingPage;

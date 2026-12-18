<template>
<div class="interview-light" aria-hidden="true">
  <svg viewBox="0 0 1000 650" preserveAspectRatio="none">
    <defs>
      <linearGradient id="lzc-glow" x1=".12" y1=".08" x2=".62" y2=".94">
        <stop stop-color="#fff" stop-opacity="0"/><stop offset=".53" stop-color="#fff" stop-opacity=".14"/><stop offset=".85" stop-color="#fffcfa" stop-opacity=".57"/><stop offset=".973" stop-color="#fff" stop-opacity=".93"/><stop offset="1" stop-color="#f9fcff" stop-opacity=".25"/>
      </linearGradient>
      <linearGradient id="lzc-rose" x1="0" y1=".8" x2=".7" y2=".1">
        <stop stop-color="#f194a0" stop-opacity=".85"/><stop offset=".38" stop-color="#ffd9d9" stop-opacity=".9"/><stop offset=".7" stop-color="#fff8f5" stop-opacity=".55"/><stop offset="1" stop-color="#fff" stop-opacity="0"/>
      </linearGradient>
      <linearGradient id="lzc-azure" x1=".8" y1="1" x2=".5" y2=".16">
        <stop stop-color="#6c85b9" stop-opacity=".59"/><stop offset=".57" stop-color="#c1d1f2" stop-opacity=".78"/><stop offset=".85" stop-color="#f9fbff" stop-opacity=".85"/><stop offset="1" stop-color="#fff" stop-opacity=".1"/>
      </linearGradient>
      <filter id="lzc-soft"><feGaussianBlur stdDeviation="7"/></filter>
    </defs>
    <path d="M-10 96Q176 384 460 460L-10 640Z" fill="url(#lzc-rose)" filter="url(#lzc-soft)"/>
    <path d="M-4 195C186 547 470 380 616 664H-4Z" fill="url(#lzc-rose)"/>
    <path d="M-4 237C254 641 587 334 894 690H-4Z" fill="url(#lzc-glow)"/>
    <path d="M1120 8C816 90 801 471 350 702H1090Z" fill="url(#lzc-azure)" filter="url(#lzc-soft)"/>
    <path d="M1054 136C834 140 891 558 522 677H1010Z" fill="url(#lzc-azure)" stroke="#ffffff7a" stroke-width="2"/>
    <path d="M1062 292C881 326 850 620 608 668H1062Z" fill="url(#lzc-glow)"/>
    <path d="M-10 542Q232 710 623 662L-10 680Z" fill="url(#lzc-glow)"/>
  </svg>
</div>
</template>

<style scoped>
.interview-light { position:absolute; inset:0; overflow:hidden; pointer-events:none; z-index:-1;
  background:radial-gradient(ellipse 62% 83% at 44% 30%,#fafbff,transparent 84%),
    radial-gradient(ellipse 54% 67% at 95% 93%,#b5c7e5,transparent 99%),
    radial-gradient(ellipse 53% 85% at -5% 63%,#f5b9bd,transparent 99%),#e6eaf3 }
svg { width:100%; height:100%; opacity:.92 }
.interview-night .interview-light { background:radial-gradient(ellipse 54% 78% at 94% 102%,#33457c,transparent 98%),
  radial-gradient(ellipse 50% 72% at -4% 75%,#79334b,transparent 97%),linear-gradient(155deg,#151726,#11131e 64%,#24283f) }
.interview-night svg { opacity:.14 }
</style>

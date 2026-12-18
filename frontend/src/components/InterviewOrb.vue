<script setup lang="ts">
import { useId } from 'vue'

defineProps<{ live?: boolean; paused?: boolean; thinking?: boolean }>()
const uid = useId()
const threads = Array.from({ length: 29 }, (_, i) => ({
  d: `M-2 ${126+i*1.8} C58 ${220+i*.9} 127 ${36+i*4.1} 223 ${87+i*2.3}`,
  opacity: .17 + Math.sin(i*.23)*.12,
}))
</script>

<template>
  <div class="interview-orb" :class="{live, paused, thinking}" aria-hidden="true">
    <svg viewBox="0 0 240 240">
      <defs>
        <clipPath :id="uid+'-core'"><circle cx="120" cy="120" r="113"/></clipPath>
        <radialGradient :id="uid+'-base'" cx=".43" cy=".36" r=".68">
          <stop stop-color="#fffbf6"/><stop offset=".39" stop-color="#ffe1e1"/><stop offset=".65" stop-color="#ffc0c9"/><stop offset=".8" stop-color="#fc6c91"/><stop offset=".93" stop-color="#ab6da3"/><stop offset="1" stop-color="#fff8ed"/>
        </radialGradient>
        <radialGradient :id="uid+'-ring'" cx=".5" cy=".5" r=".5">
          <stop offset=".78" stop-color="#fff" stop-opacity="0"/><stop offset=".89" stop-color="#fff" stop-opacity=".22"/><stop offset=".955" stop-color="#fff" stop-opacity=".88"/><stop offset=".982" stop-color="#ffeff3" stop-opacity=".38"/><stop offset="1" stop-color="#787eb5" stop-opacity=".52"/>
        </radialGradient>
        <linearGradient :id="uid+'-wash'" x1=".1" y1=".2" x2=".84" y2=".82"><stop stop-color="#fffbf6"/><stop offset=".33" stop-color="#ffadba"/><stop offset=".61" stop-color="#f45176"/><stop offset=".81" stop-color="#d52964"/><stop offset="1" stop-color="#ffc1bc"/></linearGradient>
        <linearGradient :id="uid+'-flux'" x1=".02" y1=".2" x2=".94" y2=".55"><stop stop-color="#febfbf"/><stop offset=".3" stop-color="#ff6988"/><stop offset=".51" stop-color="#ffacac"/><stop offset=".69" stop-color="#fff7f2"/><stop offset=".9" stop-color="#a0bbff"/><stop offset="1" stop-color="#6578c7"/></linearGradient>
        <linearGradient :id="uid+'-film'" x1="0" y1=".9" x2=".65" y2=".3"><stop stop-color="#ffdac1"/><stop offset=".2" stop-color="#ff6986"/><stop offset=".53" stop-color="#e63966"/><stop offset=".72" stop-color="#ff939a"/><stop offset=".86" stop-color="#ffdcda"/><stop offset="1" stop-color="#fff" stop-opacity=".3"/></linearGradient>
        <linearGradient :id="uid+'-glint'" x1=".4" y1=".03" x2=".68" y2=".76"><stop stop-color="#fff" stop-opacity=".99"/><stop offset=".5" stop-color="#fff" stop-opacity=".52"/><stop offset="1" stop-color="#fff" stop-opacity="0"/></linearGradient>
        <filter :id="uid+'-silk'" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="5"/></filter>
        <filter :id="uid+'-bloom'" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="1.9"/></filter>
      </defs>
      <circle cx="120" cy="120" r="115" :fill="'url(#'+uid+'-base)'" stroke="#ffffffba" stroke-width="2"/>
      <g :clip-path="'url(#'+uid+'-core)'">
        <g class="flow">
          <path d="M-2 88C73 176 124 -5 241 70L258 240H-2Z" :fill="'url(#'+uid+'-wash)'" :filter="'url(#'+uid+'-silk)'"/>
          <path d="M-10 64C84 22 179 242 249 99L254 257H-30Z" :fill="'url(#'+uid+'-flux)'"/>
          <path d="M-1 62C87 30 176 236 252 98" stroke="#fff" stroke-width="4" fill="none" :filter="'url(#'+uid+'-bloom)'" opacity=".9"/>
          <path d="M-14 103Q66 188 142 102Q188 46 246 57L246 199Q143 302 -7 219Z" :fill="'url(#'+uid+'-film)'" opacity=".84"/>
          <path d="M-3 116Q68 186 142 102Q192 47 246 57" stroke="#fff8ec" stroke-width="2" fill="none" opacity=".9"/>
          <path d="M-1 172C58 226 129 76 207 113Q227 122 245 146V235H-10Z" :fill="'url(#'+uid+'-flux)'" opacity=".92" :filter="'url(#'+uid+'-silk)'"/>
          <g fill="none" stroke="#fff3ef" stroke-width=".64">
            <path v-for="line in threads" :key="line.d" :d="line.d" :opacity="line.opacity" />
          </g>
          <path d="M14 158C79 242 171 128 217 146Q179 251 119 251T14 158" :fill="'url(#'+uid+'-film)'" opacity=".64"/>
        </g>
        <g fill="none" stroke-linecap="round">
          <path d="M24 147C13 111 33 49 71 30" stroke="#fff3e3" stroke-width="6" opacity=".92" :filter="'url(#'+uid+'-bloom)'"/>
          <path d="M163 23Q207 46 215 89" stroke="#ffe2fa" stroke-width="7" :filter="'url(#'+uid+'-silk)'"/>
          <path d="M221 111Q222 189 145 214" stroke="#e0eeff" stroke-width="7" :filter="'url(#'+uid+'-bloom)'"/>
          <path d="M51 188Q91 223 142 216" stroke="#fff4d5" stroke-width="4" :filter="'url(#'+uid+'-bloom)'"/>
        </g>
      </g>
      <ellipse cx="104" cy="61" rx="70" ry="37" :fill="'url(#'+uid+'-glint)'" transform="rotate(-21 104 61)"/>
      <ellipse cx="73" cy="45" rx="21" ry="5.8" fill="#ffffffdb" transform="rotate(-29 73 45)" :filter="'url(#'+uid+'-bloom)'"/>
      <circle cx="120" cy="120" r="115" :fill="'url(#'+uid+'-ring)'"/>
      <path d="M21 69A112 112 0 0 1 150 12M176 216Q212 194 225 158" stroke="#fff" stroke-width="3" stroke-linecap="round" fill="none"/>
      <g v-if="live" class="meter" stroke="#fff" stroke-width="5.5" stroke-linecap="round"><path d="M88 115v10"/><path d="M99 106v28"/><path d="M110 97v46"/><path d="M121 109v22"/><path d="M132 101v38"/><path d="M143 108v24"/><path d="M154 117v6"/></g>
    </svg>
  </div>
</template>

<style scoped>
.interview-orb { width:var(--orb-size,120px); aspect-ratio:1; position:relative; isolation:isolate; flex:none; pointer-events:none }
.interview-orb::before,.interview-orb::after { content:""; position:absolute; z-index:-1; border-radius:50% }
.interview-orb::before { inset:5% -17%; background:linear-gradient(110deg,#ff899b36,#789ff42b); filter:blur(17px) }
.interview-orb::after { inset:97% 14% -5%; background:linear-gradient(90deg,#e94f7e60,#9a81d064,#3778d758); filter:blur(7px) }
.interview-orb>svg { width:100%; height:100%; overflow:visible; animation:breathe 6s ease-in-out infinite }
.flow { transform-origin:120px 119px; animation:drift 9s ease-in-out infinite }
.thinking .flow { animation-duration:2.4s }
.live .meter path { animation:pulse .8s ease-in-out infinite alternate; transform-box:fill-box; transform-origin:center }
.meter path:nth-child(even){animation-delay:-.58s}
.meter path:nth-child(3n){animation-delay:-.32s}
.paused { filter:grayscale(.85); opacity:.72 }
.paused * { animation-play-state:paused }
@keyframes drift { 0%,100%{transform:rotate(-7deg) scale(1.04)} 50%{transform:rotate(13deg) scale(1.1)} }
@keyframes breathe { 0%,100%{transform:translateY(1.5%)} 50%{transform:translateY(-2.5%)} }
@keyframes pulse { from{transform:scaleY(.35)} to{transform:scaleY(1)} }
@media(prefers-reduced-motion:reduce){.interview-orb *{animation:none!important}}
</style>

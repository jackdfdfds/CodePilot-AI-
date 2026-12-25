<template>
  <svg class="flight-art" width="368" height="174" viewBox="0 0 368 174" aria-hidden="true" fill="none">
    <defs>
      <pattern id="plot" width="14" height="14" patternUnits="userSpaceOnUse">
        <circle cx="2" cy="2" r=".95" fill="currentColor" opacity=".48" />
      </pattern>
      <radialGradient id="fade">
        <stop offset=".35" stop-color="#fff" />
        <stop offset="1" stop-color="#fff" stop-opacity="0" />
      </radialGradient>
      <mask id="soft"><ellipse cx="195" cy="85" rx="173" ry="86" fill="url(#fade)" /></mask>
      <linearGradient id="wing" x1="188" x2="315" y1="97" y2="33" gradientUnits="userSpaceOnUse">
        <stop stop-color="#8cbeff" />
        <stop offset=".55" stop-color="#548cfe" />
        <stop offset="1" stop-color="#375beb" />
      </linearGradient>
      <linearGradient id="edge" x1="235" x2="310" y1="117" y2="35" gradientUnits="userSpaceOnUse">
        <stop stop-color="#3347de" />
        <stop offset="1" stop-color="#5f91ff" />
      </linearGradient>
      <linearGradient id="inner" x1="270" x2="220" y1="60" y2="105" gradientUnits="userSpaceOnUse">
        <stop stop-color="#273dba" />
        <stop offset="1" stop-color="#172da9" />
      </linearGradient>
      <radialGradient id="halo">
        <stop stop-color="#5f9eff" stop-opacity=".18" />
        <stop offset="1" stop-color="#8aaeff" stop-opacity="0" />
      </radialGradient>
    </defs>
    <ellipse cx="237" cy="100" rx="124" ry="62" fill="url(#halo)" />
    <path d="M0 0h368v174H0z" fill="url(#plot)" mask="url(#soft)" />
    <g stroke="currentColor" stroke-linecap="round">
      <path
        opacity=".7"
        stroke-width="1.4"
        stroke-dasharray="3 6"
        d="M5 107c59-19 110 59 142 7 15-23-11-47-29-26-18 21 29 65 93 20"
      />
      <path opacity=".45" d="M143 66l53-16m-29 9-12 4m101 79 25-12m-10 11 34-16M177 28l27-8" />
      <path stroke-width="1.6" d="M319 79h9m-4.5-4.5v9M93 71h6m-3-3v6M204 136h7m-3.5-3.5v7" />
    </g>
    <path
      fill="currentColor"
      d="m164 36 2.8 7.2L174 46l-7.2 2.7L164 56l-2.7-7.3L154 46l7.3-2.8zM302 100l1.8 5.1L309 107l-5.2 1.7L302 114l-1.7-5.3L295 107l5.3-1.9z"
    />
    <g stroke-linejoin="round" stroke-width=".65">
      <path d="m210 83 12 37 79-85z" fill="url(#inner)" stroke="#3b4ad2" />
      <path d="m221.5 120.5 13.8-34.4L304 33z" fill="#88adfe" stroke="#7497fa" />
      <path d="M171 72q-3-1 .3-2.1L308 29.5q3-.8 1.5 1.2L211 85z" fill="url(#wing)" stroke="#6ba2ff" />
      <path d="m224 92 85-62q2-1 .8 1.5l-49 96q-1.2 2-3 .2z" fill="url(#edge)" stroke="#4667f5" />
      <path d="m211 85 98-55-85 62-2 28z" fill="#2841b7" stroke="#2542c7" />
      <path d="m225 92 83-61" stroke="#cadfff" />
      <path d="M171 70.5 307 30" stroke="#b9daff" />
    </g>
  </svg>
</template>

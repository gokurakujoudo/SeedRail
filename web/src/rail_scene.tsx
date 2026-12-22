import React from 'react'

export function RailScene() {
  return (
    <svg className="landscape" viewBox="0 0 660 590" fill="none" preserveAspectRatio="xMidYMax slice" aria-hidden>
      <defs>
        <linearGradient id="sun" x2="0" y2="1">
          <stop stopColor="#f8efbc" />
          <stop offset="1" stopColor="#cfeca0" />
        </linearGradient>
        <linearGradient id="valley" x2="0" y2="1">
          <stop stopColor="#4c986d" />
          <stop offset="1" stopColor="#074639" />
        </linearGradient>
        <pattern id="grain" width="24" height="24" patternUnits="userSpaceOnUse">
          <circle cx="2" cy="2" r="1" fill="#f0ffde" opacity=".14" />
        </pattern>
      </defs>
      <path fill="url(#grain)" d="M0 0h660v590H0z" />
      <circle cx="441" cy="187" r="79" fill="url(#sun)" />
      <g stroke="#d7f4be" opacity=".32">
        <circle cx="441" cy="187" r="96" />
        <circle cx="441" cy="187" r="115" />
        <path d="M0 147h204l72-72h106m278 35h-53l-44 44H454m-454 36h228l74-74" />
      </g>
      <g fill="#d7f4be">
        <circle cx="204" cy="147" r="4" />
        <circle cx="302" cy="116" r="4" />
        <circle cx="607" cy="110" r="4" />
      </g>
      <path d="M0 288L91 212l64 16 93-48 60 47 46-12 105 39 112-73 89-49v458H0Z" fill="#71ac82" />
      <path d="M0 213Q134 178 290 259T660 200V590H0Z" fill="#438664" />
      <path d="M0 295Q145 199 345 288T660 300V590H0Z" fill="url(#valley)" />
      <path d="M0 285Q152 253 289 395L0 535Z" fill="#17634c" />
      <path d="M660 285Q490 291 422 353T120 590H660Z" fill="#0a4e40" />
      <path d="M0 370Q135 301 343 524L280 590H0Z" fill="#073f34" />
      <g fill="none" stroke="#b9dc96" opacity=".28">
        {Array.from({ length: 10 }, (_, i) => (
          <path key={i} d={'M660 ' + (329 + i * 16) + ' Q535 ' + (320 + i * 21) + ' 359 ' + (512 + i * 16)} />
        ))}
      </g>
      <path
        d="M421 280C289 302 530 317 423 381C365 415 241 422 2 590H472C479 461 536 392 485 345S352 301 421 280Z"
        fill="#0a352e"
      />
      <g stroke="#c9edac" strokeWidth="4">
        <path d="M421 280C310 302 543 320 433 384C365 427 266 426 74 590" />
        <path d="M421 280C337 302 560 320 459 399C396 451 388 504 374 590" />
      </g>
      <g stroke="#87b88c" strokeWidth="7">
        <path d="M93 551L422 580M164 505L426 530M237 468L431 489M309 433L443 456M361 410L463 431M409 393L474 407M438 377L488 384M451 359L486 362M451 345L475 345" />
      </g>
      <g stroke="#dff7ae" strokeWidth="2">
        <path d="M127 424V297h64l46-46h59" />
        <path d="M561 446v-96h50l49-49" />
      </g>
      <g fill="#e0f9b0" stroke="#21664a" strokeWidth="5">
        <circle cx="127" cy="424" r="11" />
        <circle cx="296" cy="251" r="8" />
        <circle cx="561" cy="446" r="11" />
      </g>
    </svg>
  )
}

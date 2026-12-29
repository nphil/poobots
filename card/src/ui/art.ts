/** The Litter-Robot 4 from the front, drawn from a photo of the real one. The parts that move or fill have a `data-part`; picture.ts moves them. */
import { BACK_CHAMBER, CX, CY, FRONT_CHAMBER, PORT_SHAPE, SIEVE_LINE } from "../core/litter.ts";

/** One clump, centred on 0,0. */
const CLUMP = `<path d="M-9.5 1.5C-10 -3 -5.5 -6 -.5 -5.6C5 -5.8 9.6 -3.4 9.5 1C9.4 4.2 5 5.4 0 5.3C-5 5.5 -9.2 4.6 -9.5 1.5Z" fill="var(--clump)"/><path d="M-6.5 -1.4C-5 -4 -1 -4.6 2.6 -4" fill="none" stroke="var(--clump-light)" stroke-width="1.6" stroke-linecap="round"/>`;

const at = (degrees: number, radius: number): string => {
  const angle = (degrees * Math.PI) / 180;
  return `${(CX + radius * Math.cos(angle)).toFixed(1)} ${(CY + radius * Math.sin(angle)).toFixed(1)}`;
};
const LIGHT_BAR = `M${at(-65, 117)}A117 117 0 0 1 ${at(-45, 117)}`;

/** The recess at the front of the drawer, used as a window into it: its lowest point and its height. */
export const WINDOW = { left: 84, width: 152, bottom: 290, height: 28 };

/** The top of the waste: through its height (as y) at the left, in the middle and at the right, and level towards the walls. */
export function crest([left, middle, right]: readonly number[], x: number, width: number): string {
  const at = (share: number): string => (x + share * width).toFixed(1);
  const [a, b, c] = [left!.toFixed(1), middle!.toFixed(1), right!.toFixed(1)];
  return `M${at(0)} ${a}H${at(0.2)}C${at(0.35)} ${a} ${at(0.35)} ${b} ${at(0.5)} ${b}S${at(0.65)} ${c} ${at(0.8)} ${c}H${at(1)}`;
}
const RECESS = "M90 259Q160 264 230 259V267C229 281 214 288.500 190 290H130C106 288.500 91 281 90 267Z";
const BODY = "M63.500 203C64 225 66 250 70.500 280C73 296 76 309 79 316C83 325 90 329 101 331.500C118 334.500 138 335 160 335S202 334.500 219 331.500C230 329 237 325 241 316C244 309 247 296 249.500 280C254 250 256 225 256.500 203Z";

/** Litter, in the globe and, finer because it is drawn larger, in the hopper. */
const GRAINS = `<circle cx="3" cy="4" r="1" fill="#8d8577"/><circle cx="11" cy="2.5" r=".8" fill="#f3eee4"/><circle cx="8" cy="9.5" r="1.1" fill="#a59c8d"/><circle cx="15" cy="8" r=".8" fill="#80786b"/>`;
const LITTER_FILLS = `<linearGradient id="litter" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ddd6c9"/><stop offset=".5" stop-color="#bfb7a9"/><stop offset="1" stop-color="#9c9486"/></linearGradient>
    <pattern id="grains" width="17" height="13" patternUnits="userSpaceOnUse">${GRAINS}</pattern>`;

/** The LitterHopper as you see it when you fill it, drawn from a photo: 43 wide, 49 high. `.fill` is the litter in it. */
const GLASS = "M2.300 5H40.700L37.500 27.700C37.100 29.900 35.500 30.900 32.700 30.900H10.300C7.500 30.900 5.900 29.900 5.500 27.700Z";
const FOOT = "M5.500 27.700C5.900 29.900 7.500 30.900 10.300 30.900H32.700C35.500 30.900 37.100 29.900 37.500 27.700L35 43.800C34.600 46.300 33.300 47.500 30.900 47.500H12.100C9.700 47.500 8.400 46.300 8 43.800Z";
const TANK_FILLS = `<linearGradient id="smoke" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#3a434f"/><stop offset="1" stop-color="#12161c"/></linearGradient>
    <linearGradient id="foot" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="var(--shell-low)"/><stop offset=".25" stop-color="var(--shell)"/><stop offset=".55" stop-color="var(--shell-high)"/><stop offset="1" stop-color="var(--shell-low)"/></linearGradient>
    <pattern id="fine" width="17" height="13" patternUnits="userSpaceOnUse" patternTransform="scale(.42)">${GRAINS}</pattern>
    <clipPath id="tank"><path d="${GLASS}"/></clipPath>`;
const TANK = `<path d="${FOOT}" fill="url(#foot)" stroke="var(--edge)"/>
    <path d="${GLASS}" fill="url(#smoke)"/>
    <g clip-path="url(#tank)">
      <g class="fill"><path d="M0 9.500C5 8 9 7.700 14 8.200S23 9.700 29 8.600S38 8 43 9V60H0Z" fill="url(#litter)"/><path d="M0 9.500H43V60H0Z" fill="url(#fine)" opacity=".6"/></g>
      <path d="M37 5L33.800 31" stroke="#fff" stroke-opacity=".2" stroke-width="1.500"/>
    </g>
    <path class="glass" d="${GLASS}" fill="none" stroke="var(--edge)"/>
    <rect x="1" y="1.200" width="41" height="4" rx="1.500" fill="var(--shell)" stroke="var(--edge)"/>`;

export const HOPPER_ART = `
<svg viewBox="0 0 43 49" aria-hidden="true" focusable="false">
  <defs>
    ${LITTER_FILLS}
    ${TANK_FILLS}
  </defs>
  ${TANK}
</svg>`;

export const ART = `
<svg viewBox="30 6 260 338" aria-hidden="true" focusable="false">
  <defs>
    <radialGradient id="ground"><stop offset="0" stop-color="#000" stop-opacity=".34"/><stop offset=".6" stop-color="#000" stop-opacity=".13"/><stop offset="1" stop-color="#000" stop-opacity="0"/></radialGradient>
    <radialGradient id="ring" gradientUnits="userSpaceOnUse" cx="160" cy="132" r="121" fx="154" fy="124">
      <stop offset=".7" stop-color="var(--shell-low)"/><stop offset=".78" stop-color="var(--shell)"/><stop offset=".88" stop-color="var(--shell-high)"/><stop offset=".95" stop-color="var(--shell)"/><stop offset="1" stop-color="var(--shell-low)"/>
    </radialGradient>
    <linearGradient id="shade" x1=".15" y1="0" x2=".85" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".25"/><stop offset=".45" stop-color="#fff" stop-opacity="0"/><stop offset="1" stop-color="#0b1522" stop-opacity=".16"/></linearGradient>
    <linearGradient id="base" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="var(--shell-low)"/><stop offset=".09" stop-color="var(--shell)"/><stop offset=".5" stop-color="var(--shell-high)"/><stop offset=".91" stop-color="var(--shell)"/><stop offset="1" stop-color="var(--shell-low)"/></linearGradient>
    <linearGradient id="front" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="var(--shell)"/><stop offset=".45" stop-color="var(--shell-high)"/><stop offset=".8" stop-color="var(--shell)"/><stop offset="1" stop-color="var(--shell-low)"/></linearGradient>
    <linearGradient id="lip" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="var(--shell-high)"/><stop offset=".35" stop-color="var(--shell)"/><stop offset="1" stop-color="var(--shell-low)"/></linearGradient>
    <radialGradient id="inside" gradientUnits="userSpaceOnUse" cx="160" cy="112" r="104"><stop offset="0" stop-color="#2c343f"/><stop offset=".7" stop-color="#1a1f27"/><stop offset="1" stop-color="#0e1116"/></radialGradient>
    <radialGradient id="night" gradientUnits="userSpaceOnUse" cx="160" cy="44" r="150"><stop offset="0" stop-color="#ffe9c4" stop-opacity=".62"/><stop offset=".5" stop-color="#ffd9a0" stop-opacity=".18"/><stop offset="1" stop-color="#ffd9a0" stop-opacity="0"/></radialGradient>
    ${LITTER_FILLS}
    ${TANK_FILLS}
    <pattern id="holes" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(38)"><circle cx="4" cy="4" r="1.9" fill="#12161c"/></pattern>
    <clipPath id="opening"><circle cx="160" cy="132" r="90"/></clipPath>
    <clipPath id="chamber"><path data-part="front" d="${FRONT_CHAMBER}"/></clipPath>
    <clipPath id="store"><path data-part="back" d="${BACK_CHAMBER}"/></clipPath>
    <clipPath id="window"><path d="${RECESS}"/></clipPath>
    <clipPath id="body"><path d="${BODY}"/></clipPath>
  </defs>

  <ellipse cx="160" cy="333.500" rx="112" ry="8.500" fill="url(#ground)"/>

  <g data-part="hopper" transform="translate(178 58) scale(2.900)">${TANK}</g>
  <path d="${BODY}" fill="url(#base)" stroke="var(--edge)"/>
  <path d="M67 214C68 232 70 246 72.500 257C76 278 80 294 88 306C97 320 118 330 160 330S223 320 232 306C240 294 244 278 247.500 257C250 246 252 232 253 214Z" fill="url(#front)" stroke="var(--seam)" stroke-width=".9"/>
  <path d="M72.500 256.500Q160 265.500 247.500 256.500" fill="none" stroke="var(--seam)" stroke-width="1.100"/>
  <g clip-path="url(#body)" fill="none" stroke="#0b1522"><circle cx="160" cy="135" r="122" stroke-width="9" opacity=".07"/><circle cx="160" cy="133.500" r="121" stroke-width="4" opacity=".1"/></g>
  <g clip-path="url(#window)">
    <rect x="84" y="254" width="152" height="40" fill="#0f1217"/>
    <path data-part="waste" fill="var(--waste)"/>
    <path data-part="crest" fill="none" stroke="var(--waste-light)" stroke-width="1.500"/>
    <g data-part="drops">${CLUMP}</g>
    <path d="M84 254H236V264Q160 269 84 264Z" fill="#000" opacity=".3"/>
  </g>
  <path d="${RECESS}" fill="none" stroke="var(--seam)" stroke-width="1.100"/>

  <g data-part="globe"><circle cx="160" cy="132" r="110" fill="url(#ring)"/><circle cx="160" cy="132" r="110" fill="#0b1522" opacity=".22"/><circle cx="160" cy="132" r="110" fill="none" stroke="var(--edge)"/></g>
  <g clip-path="url(#opening)">
    <circle cx="160" cy="132" r="91" fill="url(#inside)"/>
    <path d="M160 41A91 91 0 1 0 160.100 41ZM162 50A87 87 0 1 1 161.900 50Z" fill="#000" fill-rule="evenodd" opacity=".35"/>
    <g data-part="drum">
      <circle cx="160" cy="132" r="83" fill="none" stroke="#fff" stroke-opacity=".08" stroke-width="7" stroke-dasharray="2.500 11.990"/>
      <path d="M${at(330, 40)}L${at(330, 80)}M${at(20, 44)}L${at(20, 80)}M${at(75, 48)}L${at(75, 80)}M${at(130, 48)}L${at(130, 80)}" stroke="#fff" stroke-opacity=".06" stroke-width="2" stroke-linecap="round"/>
      <path d="${PORT_SHAPE}" fill="#050608" stroke="#56616f" stroke-width="1.500" stroke-linejoin="round"/>
    </g>
    <g clip-path="url(#chamber)"><g data-part="frontBed"><path d="M-110 0Q-92 -2.500 -74 0T-38 0T-2 0T34 0T70 0T110 0V190H-110Z" fill="url(#litter)"/><path d="M-110 3H110V190H-110Z" fill="url(#grains)" opacity=".5"/></g></g>
    <g clip-path="url(#store)"><g data-part="backBed"><path d="M-110 0Q-92 -2.500 -74 0T-38 0T-2 0T34 0T70 0T110 0V190H-110Z" fill="url(#litter)"/><path d="M-110 3H110V190H-110Z" fill="url(#grains)" opacity=".5"/></g></g>
    <g data-part="sieve">
      <path d="${BACK_CHAMBER}" fill="#3a4452" fill-opacity=".72"/>
      <path d="${BACK_CHAMBER}" fill="url(#holes)"/>
      <path d="${SIEVE_LINE}" fill="none" stroke="#77859a" stroke-width="2.600" stroke-linecap="round"/>
    </g>
    <g data-part="clump">${CLUMP}</g><g data-part="clump">${CLUMP}</g><g data-part="clump">${CLUMP}</g><g data-part="clump">${CLUMP}</g>
    <g data-part="pour" fill="#d8d1c3">${[-9, 3, -3, 8, -6, 1, 6, -1].map((x, i) => `<circle cx="${160 + x}" cy="48" r="${i % 2 ? 1.7 : 1.3}" style="--i:${i}"/>`).join("")}</g>
    <g data-part="cat">
      <path d="M160 122C140 122 131 140 125 163C118 188 120 206 132 210H188C200 206 202 188 195 163C189 140 180 122 160 122Z" fill="var(--fur)"/>
      <path d="M125 163C118 188 120 206 132 210H146C137 198 134 180 139 160C134 158 128 158 125 163ZM195 163C202 188 200 206 188 210H174C183 198 186 180 181 160C186 158 192 158 195 163Z" fill="var(--fur-low)" opacity=".55"/>
      <path d="M144 134C147 152 153 162 160 164C167 162 173 152 176 134Z" fill="var(--fur-high)"/>
      <path d="M160 170V208" stroke="var(--fur-low)" stroke-width="1.800" stroke-linecap="round"/>
      <path d="M134 106C133 97 134 86 136.500 79C137.300 76.500 139.800 76.300 141.500 78L152 88.500C157 87.300 163 87.300 168 88.500L178.500 78C180.200 76.300 182.700 76.500 183.500 79C186 86 187 97 186 106C188 124 177 135 160 135S132 124 134 106Z" fill="var(--fur)"/>
      <path d="M139.300 85L147 92.500C143.500 94.500 141 97 139 100C138.400 95 138.500 90 139.300 85ZM180.700 85L173 92.500C176.500 94.500 179 97 181 100C181.600 95 181.500 90 180.700 85Z" fill="#c99b92" opacity=".75"/>
      <path d="M160 116C150 116 145.500 121 146 126.500C146.600 132 152 135 160 135S173.400 132 174 126.500C174.500 121 170 116 160 116Z" fill="var(--fur-high)"/>
      <path d="M144.500 110.500C146 104.500 153 104.500 155 111C152.500 115 146.500 115 144.500 110.500ZM165 111C167 104.500 174 104.500 175.500 110.500C173.500 115 167.500 115 165 111Z" fill="var(--eyes)"/>
      <path class="pupils" d="M151 105.500V113.500M169 105.500V113.500" stroke="#101318" stroke-width="2.400" stroke-linecap="round"/>
      <path class="stripes" d="M160 90V99M153.500 91.500L155 98.500M166.500 91.500L165 98.500M136 117L143 118.500M184 117L177 118.500M137 124L143.500 123.500M183 124L176.500 123.500M127 172L136 175M126 184L135 186M193 172L184 175M194 184L185 186" fill="none" stroke="var(--fur-low)" stroke-width="2.200" stroke-linecap="round"/>
      <circle cx="151.500" cy="108.600" r="1.300" fill="#fff"/><circle cx="171.700" cy="108.600" r="1.300" fill="#fff"/>
      <path d="M156.800 118.500H163.200L160 122Z" fill="#b9857b"/>
      <path d="M160 122V124.500M160 124.500C158.500 127 155.500 127.200 154 125.600M160 124.500C161.500 127 164.500 127.200 166 125.600" fill="none" stroke="#8c7d72" stroke-width="1.200" stroke-linecap="round"/>
    </g>
    <circle data-part="night" cx="160" cy="132" r="91" fill="url(#night)"/>
    <path d="M76 170C102 194 130 205 160 205C190 205 218 194 244 170V230H76Z" fill="url(#lip)"/>
    <path d="M76 170C102 194 130 205 160 205C190 205 218 194 244 170" fill="none" stroke="var(--shell-high)" stroke-width="1.500"/>
    <g fill="#aeb7c2" opacity=".75"><circle cx="137" cy="50.500" r="1.700"/><circle cx="148.500" cy="48" r="1.700"/><circle cx="160" cy="47" r="1.700"/><circle cx="171.500" cy="48" r="1.700"/><circle cx="183" cy="50.500" r="1.700"/></g>
  </g>

  <g data-part="bonnet">
    <path d="M160 12A120 120 0 1 1 159.900 12ZM160 44A88 88 0 1 0 160.100 44Z" fill="url(#ring)" fill-rule="evenodd"/>
    <path d="M160 12A120 120 0 1 1 159.900 12ZM160 44A88 88 0 1 0 160.100 44Z" fill="url(#shade)" fill-rule="evenodd"/>
    <circle cx="160" cy="132" r="120" fill="none" stroke="var(--edge)"/>
    <circle cx="160" cy="129" r="113" fill="none" stroke="var(--shell-low)" stroke-width="1.100"/>
    <circle cx="160" cy="132" r="88.500" fill="none" stroke="#000" stroke-opacity=".3" stroke-width="1.500"/>
    <g data-part="light" fill="none" stroke-linecap="round"><path d="${LIGHT_BAR}" stroke="var(--light)" stroke-width="14" opacity=".22"/><path d="${LIGHT_BAR}" stroke="var(--light)" stroke-width="5.500"/></g>
  </g>
</svg>`;

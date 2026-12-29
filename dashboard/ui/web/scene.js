/* Karachi from the sea: port cranes, Habib Bank Plaza, Mazar-e-Quaid, Mohatta Palace, towers, palms and a dhow. */
function scene() {
  const block = (x, w, h) => `<rect x="${x}" y="${132 - h}" width="${w}" height="${h}"/>`;
  const far = [[0, 50, 30], [56, 34, 46], [96, 60, 24], [270, 40, 52], [316, 56, 34], [380, 30, 60], [420, 66, 28], [640, 44, 48], [690, 30, 66], [726, 70, 30], [1030, 40, 44], [1076, 62, 30], [1300, 34, 58], [1340, 70, 34], [1470, 46, 50], [1520, 80, 28]].map(b => block(...b)).join('');
  const crane = x => `<path d="M${x} 132V62h6v70zM${x + 34} 132V62h6v70zM${x - 6} 58h88v6h-88zM${x + 18} 58l4-26h3l4 26zM${x + 23} 34l52 26v3L${x + 23} 38zM${x + 66} 64h2v22h-2zM${x + 61} 86h12v8h-12zM${x} 96h40v4h-40z"/>`;
  const palm = (x, h) => `<path d="M${x} 132q3-${h / 2} 1-${h}h3q3 ${h / 2} 1 ${h}zM${x + 2} ${132 - h}q-14-8-22 4 10-4 22-1q-8-16-20-12 14-2 20 9q-1-18 12-20-9 7-10 19q10-12 22-6-12-1-20 8q14-3 19 9-10-10-21-7z"/>`;
  const quaid = `<path d="M878 132v-10h164v10zM894 122v-8h132v8zM916 114V74h88v40h-22V98q0-14-22-22-22 8-22 22v16zM912 74v-6h96v6zM926 68q0-30 34-40 34 10 34 40zM958 28v-9h4v9z"/>`;
  const mohatta = `<path d="M1150 132V92h140v40h-10v-18q-6-12-12 0v18h-12v-18q-6-12-12 0v18h-12v-18q-6-12-12 0v18h-12v-18q-6-12-12 0v18h-12v-18q-6-12-12 0v18zM1146 92v-5h148v5zM1194 87V76h52v11zM1196 76q0-20 24-28 24 8 24 28zM1218 48v-9h4v9zM1154 87V72h18v15zM1153 72q2-12 10-15 8 3 10 15zM1268 87V72h18v15zM1267 72q2-12 10-15 8 3 10 15z"/>`;
  const towers = `<path d="M560 132V38h34v94zM557 38v-5h40v5zM1392 132l6-112 10-12 10 12 6 112zM1432 132V70h22v62z"/>`;
  const dhow = `<path d="M400 150h70l-10 9h-46zM434 148v-40l2-2 26 36zM431 148l-24-4 24-32z"/>`;
  const lights = [[566, 46], [580, 58], [566, 74], [580, 90], [566, 106], [930, 100], [986, 100], [1168, 100], [1216, 98], [1262, 100], [1402, 40], [1408, 62], [1400, 84], [1410, 104], [276, 88], [388, 80], [696, 74], [1308, 82], [62, 92], [650, 92], [1482, 90], [1218, 66], [956, 50]].map(q => `<rect x="${q[0]}" y="${q[1]}" width="4" height="5" rx="1"/>`).join('');
  const slits = [[562, 44, 30, 9], [1396, 36, 16, 10], [1436, 76, 14, 5], [272, 86, 36, 4], [384, 78, 22, 5], [694, 72, 22, 5], [1304, 80, 26, 5]].map(([x, y, w, n]) => Array.from({ length: n }, (_, i) => `<rect x="${x}" y="${y + i * 9}" width="${w}" height="2"/>`).join('')).join('');
  return `<svg class="scene" viewBox="0 0 1600 180" preserveAspectRatio="xMidYMax slice" aria-hidden="true">
  <g class="far">${far}</g>
  <g class="near">${crane(130)}${crane(208)}${towers}${quaid}${mohatta}${palm(848, 46)}${palm(1068, 38)}${palm(1112, 52)}${palm(1340, 40)}<path d="M0 132v-8h120l20 5h700l30-5h600l40 4h90v4z"/></g>
  <g class="slits">${slits}</g>
  <rect class="sea" y="132" width="1600" height="48"/>
  <g class="reflect">${[566, 580, 930, 986, 1168, 1216, 1262, 1402, 1410, 276, 388, 696, 1308].map(x => `<path d="M${x + 2} 136v${12 + x % 17}"/>`).join('')}</g>
  <g class="lights">${lights}</g>
  <g class="near">${dhow}</g>
  <path class="swell" d="M0 148q40-6 80 0t80 0 80 0 80 0 80 0 80 0 80 0 80 0 80 0 80 0 80 0 80 0 80 0 80 0 80 0 80 0 80 0 80 0 80 0 80 0"/>
  <path class="swell" d="M-40 164q50-7 100 0t100 0 100 0 100 0 100 0 100 0 100 0 100 0 100 0 100 0 100 0 100 0 100 0 100 0 100 0 100 0 100 0"/>
  </svg>`;
}

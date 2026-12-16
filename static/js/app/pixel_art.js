// -- Dibujos de píxeles ----------------------------------------------------------
function hashString(text) {
  var hash = 2166136261;
  for (var i = 0; i < text.length; i++) {
    hash ^= text.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

// Generador pseudoaleatorio con semilla: el mismo nombre da siempre el mismo dibujo.
function seededRandom(seed) {
  var state = seed || 1;
  return function() {
    state = Math.imul(state ^ (state >>> 15), 1 | state);
    state ^= state + Math.imul(state ^ (state >>> 7), 61 | state);
    return ((state ^ (state >>> 14)) >>> 0) / 4294967296;
  };
}

function pixelSvg(rows, palette, cls) {
  var width = rows[0].length;
  var height = rows.length;
  var rects = '';
  // Los píxeles seguidos del mismo color van en un solo rectángulo: los
  // dibujos grandes (los jefes de la escena) pesan bastante menos.
  rows.forEach(function(row, y) {
    for (var x = 0; x < row.length; ) {
      var run = 1;
      while (x + run < row.length && row[x + run] === row[x]) {
        run++;
      }
      var color = palette[row[x]];
      if (color) {
        rects += '<rect x="' + x + '" y="' + y + '" width="' + run + '" height="1" fill="' + color + '"/>';
      }
      x += run;
    }
  });
  return '<svg class="' + cls + '" viewBox="0 0 ' + width + ' ' + height + '" shape-rendering="crispEdges" aria-hidden="true">' + rects + '</svg>';
}

// Bloque de 8x8 con los colores del nombre: el logo de los modpacks que no
// tienen uno propio. Simétrico y con luz arriba a la izquierda, como un
// bloque de verdad.
function packBlockSvg(name) {
  var random = seededRandom(hashString(name || '?'));
  var hue = Math.floor(random() * 360);
  var sat = 35 + Math.floor(random() * 30);
  var shades = [
    'hsl(' + hue + ',' + sat + '%,30%)',
    'hsl(' + hue + ',' + sat + '%,40%)',
    'hsl(' + hue + ',' + sat + '%,50%)',
    'hsl(' + ((hue + 40) % 360) + ',' + (sat + 15) + '%,62%)'
  ];
  // Mitad de arriba al azar y la de abajo girada 180°: queda como una
  // textura de bloque (con simetría de espejo salían caras).
  var cells = [];
  for (var y = 0; y < 4; y++) {
    cells.push([]);
    for (var x = 0; x < 8; x++) {
      var r = random();
      cells[y].push(r < .14 ? '3' : r < .45 ? '2' : r < .8 ? '1' : '0');
    }
  }
  var rows = cells.map(function(row) { return row.join(''); });
  for (var y2 = 3; y2 >= 0; y2--) {
    rows.push(cells[y2].slice().reverse().join(''));
  }
  // Borde: claro arriba e izquierda, oscuro abajo y derecha.
  rows = rows.map(function(row, y) {
    return row.split('').map(function(cell, x) {
      if (y === 0 || x === 0) {
        return 'h';
      }
      if (y === 7 || x === 7) {
        return 'd';
      }
      return cell;
    }).join('');
  });
  return pixelSvg(rows, {
    0: shades[0], 1: shades[1], 2: shades[2], 3: shades[3],
    h: 'hsl(' + hue + ',' + sat + '%,58%)', d: 'hsl(' + hue + ',' + sat + '%,22%)'
  }, 'pixel-fallback');
}

// Cara genérica de 8x8 para un jugador sin cabeza descargada: tono de piel,
// pelo y ojos salen del nombre, así cada uno se distingue de los demás.
var SKIN_TONES = ['#f2c7a5', '#e0a77e', '#c68a5f', '#9c6644', '#6e4630'];
var HAIR_TONES = ['#2b1d14', '#5a3a1e', '#a0662c', '#d8b25a', '#7b3b2b', '#3a3a46'];
var EYE_TONES = ['#3a6fd0', '#4f8a3a', '#6b4a2e', '#5b4aa8'];

function playerFaceSvg(name) {
  var random = seededRandom(hashString((name || '?').toLowerCase()));
  var skin = SKIN_TONES[Math.floor(random() * SKIN_TONES.length)];
  var hair = HAIR_TONES[Math.floor(random() * HAIR_TONES.length)];
  var eye = EYE_TONES[Math.floor(random() * EYE_TONES.length)];
  var fringe = random() < .5;
  var rows = [
    'hhhhhhhh',
    'hhhhhhhh',
    fringe ? 'hssshhhs' : 'hssssssh',
    'ssssssss',
    'swessews',
    'ssssssss',
    'sssmmsss',
    'ssssssss'
  ];
  return pixelSvg(rows, { h: hair, s: skin, w: '#ffffff', e: eye, m: 'rgba(0,0,0,.28)' }, 'pixel-fallback');
}

// Logo del modpack (server-icon.png o el de la tienda) con el bloque generado
// detrás: si la imagen no existe o falla, se queda el bloque. ?v= lleva la
// fecha del archivo: al cambiar la carátula la URL es otra y no sale la vieja.
function packIconHtml(pack, cls) {
  var html = '<span class="pack-icon ' + (cls || '') + '" aria-hidden="true">' + packBlockSvg(pack.name);
  if (pack.has_icon) {
    html += '<img src="/api/modpacks/' + encodeURIComponent(pack.name) + '/icon'
      + (pack.icon_version ? '?v=' + encodeURIComponent(pack.icon_version) : '') + '" alt="" loading="lazy" decoding="async" data-pixel-img>';
  }
  return html + '</span>';
}

// Cabeza del jugador (proxy con caché en /api/players/head) con una cara
// generada detrás por si no se puede descargar.
function headHtml(name, uuid, cls) {
  var html = '<span class="player-head ' + (cls || '') + '" aria-hidden="true">' + playerFaceSvg(name || uuid);
  if (name && /^[A-Za-z0-9_]{1,16}$/.test(name)) {
    html += '<img src="/api/players/head/' + encodeURIComponent(name)
      + (uuid ? '?uuid=' + encodeURIComponent(uuid) : '') + '" alt="" loading="lazy" decoding="async" data-pixel-img>';
  }
  return html + '</span>';
}

// load/error no suben por el DOM, pero se pueden escuchar en captura: así
// vale para todas las imágenes que se pinten con innerHTML.
document.addEventListener('load', function(event) {
  if (event.target.hasAttribute && event.target.hasAttribute('data-pixel-img')) {
    event.target.parentNode.classList.add('img-ready');
  }
}, true);
document.addEventListener('error', function(event) {
  if (event.target.hasAttribute && event.target.hasAttribute('data-pixel-img')) {
    event.target.remove();
  }
}, true);

// -- Estados vacíos ilustrados ---------------------------------------------------
var EMPTY_ART = {
  chest: {
    rows: ['............', '.oooooooooo.', '.owwwwwwwwo.', '.owdwwwwdwo.', '.owwwwwwwwo.', '.ooooggoooo.',
      '.owwwggwwwo.', '.owdwwwwdwo.', '.owwwwwwwwo.', '.owwwwwwwwo.', '.oooooooooo.', '............'],
    palette: { o: '#2b1d12', w: '#9a6a3a', d: '#6e4826', g: '#e8c04a' }
  },
  sign: {
    rows: ['............', '.oooooooooo.', '.owwwwwwwwo.', '.owddddddwo.', '.owwwwwwwwo.', '.owdddddwwo.',
      '.owwwwwwwwo.', '.oooooooooo.', '.....ow.....', '.....ow.....', '.....ow.....', '....oooo....'],
    palette: { o: '#3a2716', w: '#b98a50', d: '#7a5530' }
  },
  sapling: {
    rows: ['............', '.....ll.....', '...llLll....', '..lLlllLl...', '...llsll....', '.....s......',
      '..ll.s......', '..lLls......', '...lls......', '.....s......', '..bbbbbbbb..', '..bdbbbdbb..'],
    palette: { l: '#6fbf4f', L: '#3d7a2c', s: '#7a5530', b: '#6b4a33', d: '#4a3222' }
  },
  map: {
    rows: ['............', '.oooooooooo.', '.opplppppPo.', '.olllpppppo.', '.opllpppPpo.', '.opplprprpo.',
      '.opPppprppo.', '.opllprprpo.', '.olllpppppo.', '.opplppPppo.', '.oooooooooo.', '............'],
    palette: { o: '#5a4a2a', p: '#e8dcb8', P: '#c9b98c', l: '#7fae5a', r: '#d0453d' }
  },
  spyglass: {
    rows: ['............', '..oooo......', '.oGgggo.....', '.oGgggo.....', '.oggggo.....', '.oggggo.....',
      '..oooo......', '......hh....', '.......hh...', '........hh..', '.........hh.', '............'],
    palette: { o: '#2a2a35', g: '#8fd0e8', G: '#d6f2fb', h: '#8a5a30' }
  },
  shield: {
    rows: ['............', '.oooooooooo.', '.oSssssssso.', '.osssggssso.', '.osssggssso.', '.oggggggggo.',
      '.osssggssso.', '..ossggsso..', '..ossggsso..', '...osggso...', '....oooo....', '............'],
    palette: { o: '#2a2f3a', s: '#9aa8bc', S: '#c9d4e2', g: '#6fbf4f' }
  }
};

// emptyArt('chest', 'Título', 'Texto', '<button>…</button>', true) — el
// último parámetro lo hace más pequeño (para listas dentro de tarjetas).
function emptyArt(kind, title, text, actionHtml, compact) {
  var art = EMPTY_ART[kind] || EMPTY_ART.chest;
  return '<div class="empty-art' + (compact ? ' compact' : '') + '">'
    + pixelSvg(art.rows, art.palette, 'empty-art-pic')
    + '<div><div class="empty-art-title">' + escHtml(title) + '</div>'
    + (text ? '<div class="empty-art-text">' + escHtml(text) + '</div>' : '')
    + (actionHtml ? '<div class="empty-art-action">' + actionHtml + '</div>' : '')
    + '</div></div>';
}

// -- Jefes de la escena ----------------------------------------------------------
// En el Nether y en el End no hay sol ni luna: en su sitio vuela el dragón
// del End (4 fotogramas por aleteo: arriba, bajando, abajo, subiendo; la punta
// del ala se dobla y se queda atrás) o flota un wither (2 fotogramas: las
// cabezas de los lados suben y bajan a destiempo y la cola se mece). Estilo
// Minecraft: todo cajas, con el ruido de textura de los bloques. Se pintan los
// dos en cada escena y scene.css muestra el del tema elegido y anima los
// fotogramas (--i es el número de fotograma y --n cuántos hay).
var SCENE_BOSSES = {
  dragon: {
    palette: { b: '#2e2936', B: '#4a4255', c: '#1d1a23', p: '#6f6682', P: '#91879f', q: '#564e63', w: '#3b3448', W: '#4a4259', x: '#2f2a3a', o: '#2a2531', O: '#4a4255', z: '#1b1820', f: '#221e29', F: '#2a2532', g: '#1b1821', j: '#0e0c11', e: '#d23cff', E: '#f7c4ff' },
    frames: [
      [
        '......P..............................................',
        '.....wpPP............................................',
        '.....wwppP...........................................',
        '....wWwWppP..........................................',
        '...wxwWwwppP.........................................',
        '...wxwwWwwwqqP.......................................',
        '....xwwWwWwqppP......................................',
        '...fFxwWxWqwWppP.....................................',
        '....fwxxwqwxwwppP....................................',
        '.....wwwqqwwwwwppq...................................',
        '.....wWqqwwwwwwwqpP..................................',
        '.....wqqWxwWwwqqwwpf.................................',
        '.....xqxwwwwwqqwwwpPf................................',
        '.....qwwwwwqqWxwxwWpP..................PP..PP........',
        '......fwwwqqxwwwwwwppf.................qp..pq........',
        '.......fqqwWwwwwwwxwpPf...............BBBBBBBB.......',
        '.......qqfwwwwWwwwwwxpfg..............bbBbBbbb.......',
        '......q...fWwxwwwWwwwpPff...........ppbbcbbbbc.......',
        '.......wxww.wwwwwwwwwwpPff..........pqbbbcbeEbBBBjBjB',
        '........WxxwwwWwwwxwxwpppqf.pp..pp.BBBbbBbbeeccbcBbcb',
        '........wxwwwwxwxWwWwwxpPpffpp..pp.BcBBbbcbbcbbBbbcbb',
        '.........xwwwxwwwxwwwwWwpBBBBBBBBBBBbBbcbbBbBbccccccc',
        '..........xwWwwwwwxWxwWBpPbbbbccbbbbbbcccccccc.......',
        '......qp...wwwwwwwwwbbbbbpbccbBbbbccbbb..j..jj.j.....',
        '.pP...pp..BBwwwWwbbbBcbccBbbbbbbbcBcccc.jjjjjjjjj.jj.',
        '.pp..BBBBBbbbwbbbbbbBbcbbBcbcBcbBbb..................',
        'BBBBBbbccbbbBbbbbbcccbbbbBbBbbbcccc..................',
        'BccbbccccccccccbcbbccbbBbbbbbBc......................',
        '...............bBbbbbbbBBbbbcbb......................',
        '...............cccccccccccccccc......................',
        '.................BBB......BBB........................',
        '.................bbb......bbB........................',
        '.................bbb......Bbc........................',
        '.................ccc......ccc........................',
        '................BBBBB.....BBBBB......................',
        '................bbBbb.....bBbcB......................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................'
      ],
      [
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        'wP...................................................',
        'WpP..................................................',
        'wwpP.................................................',
        'wxwpP................................................',
        'xwwxpPq..............................................',
        'xwwwwqP................................PP..PP........',
        'wWxWqwpPP..............................qp..pq........',
        'wWWqwwwppP............................BBBBBBBB.......',
        'xwqqwwWwppP...........................bbBbBbbb.......',
        'xqqwwxwwwppqP.......................ppbbcbbbbc.......',
        'qqwwWwwwxwpqpPPP....................pqbbbcbeEbBBBjBjB',
        'qwWWwwwwWxqwppppPPP.qp..pq..pp..pp.BBBbbBbbeeccbcBbcb',
        'wwwwWwxwwxqwwwxppppPPPgfqp..pp..pp.BcBBbbcbbcbbBbbcbb',
        '.wwWwwxwxxqwwxwwwxppppPPPBBBBBBBBBBBbBbcbbBbBbccccccc',
        '.FfxwxwwwqxwWwwwwwxWxppppPbbbbccbbbbbbcccccccc.......',
        '.FfFfwxwwqxwwwwwwwwwbbbbppbccbBbbbccbbb..j..jj.j.....',
        '.pPfggppwqwWwwwWwbbbBcbccBbbbbbbbcBcccc.jjjjjjjjj.jj.',
        '.pp..BBBBqwwwwbbbbbbBbcbbBcbcBcbBbb..................',
        'BBBBBbbcqbbbBbbbbbcccbbbbBbBbbbcccc..................',
        'BccbbcccqccwwwcbcbbccbbBbbbbbBc......................',
        '........q.wx..fbBbbbbbbBBbbbcbb......................',
        '........qw....gcccccccccccccccc......................',
        '.......q.....fg..BBB......BBB........................',
        '.......q.....f...bbb......bbB........................',
        '.................bbb......Bbc........................',
        '.................ccc......ccc........................',
        '................BBBBB.....BBBBB......................',
        '................bbBbb.....bBbcB......................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................'
      ],
      [
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.......................................PP..PP........',
        '.......................................qp..pq........',
        '......................................BBBBBBBB.......',
        '......................................bbBbBbbb.......',
        '....................................ppbbcbbbbc.......',
        '....................................pqbbbcbeEbBBBjBjB',
        '................pp..qp..pq..pp..pp.BBBbbBbbeeccbcBbcb',
        '................qP..pp..qp..pp..pp.BcBBbbcbbcbbBbbcbb',
        '...............BBBBBBBBBBBBBBBBBBBBBbBbcbbBbBbccccccc',
        '...........pP..bbbcBcbBWPPbbbbccbbbbbbcccccccc.......',
        '......qp...pp..bbbbbwwPPPpbccbBbbbccbbb..j..jj.j.....',
        '.pP...pp..BBBBBBbwwbPPPppBbbbbbbbcBcccc.jjjjjjjjj.jj.',
        '.pp..BBBBBbbbbwwwbPPpppbbBcbcBcbBbb..................',
        'BBBBBbbccbbbBwwPPPppcbbbbBbBbbbcccc..................',
        'BccbbccccccccPPPppbccbbBbbbbbBc......................',
        '..........PqPpppBbbbbbbBBbbbcbb......................',
        '.......PPPPpqw.cccccccccccccccc......................',
        '...PPqPppppwqwxgfBBB......BBB........................',
        'PPPPpqpwwwwWwqwffbbb......bbB........................',
        'ppppxqwwwWwwwqwFFbbb......Bbc........................',
        'wwwwwqqWwWWWxxqwFcccw....fccc........................',
        'wxxwwwqwwwxwwwqxBBBwB...F.BBBBB......................',
        'wwwwwwqwxxWwwwwqbwWwbf.ff.bBbcB......................',
        'WxxwWwqwwWxwwxxqfwwFf.fff............................',
        'Wwwwwxqqwwwwxfffqwwf...fF............................',
        '....gwwqwwwffFfFqqx....fF............................',
        '.....fxqwwfgffffgq...................................',
        '.....fgq..ffFFff.qq..................................',
        '........q...fff...q..................................'
      ],
      [
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.......................................PP..PP........',
        '.......................................qp..pq........',
        '......................................BBBBBBBB.......',
        '......................................bbBbBbbb.......',
        '.........PPqP.......................ppbbcbbbbc.......',
        '.....PPPPPpqpPPP....................pqbbbcbeEbBBBjBjB',
        '.PPPqPppppqwppppPPP.qp..pq..pp..pp.BBBbbBbbeeccbcBbcb',
        'PPppqpxwwxqwwwxppppPPPgfqp..pp..pp.BcBBbbcbbcbbBbbcbb',
        'ppwWqqxwxxqwwxwwwxppppPPPBBBBBBBBBBBbBbcbbBbBbccccccc',
        'xWwxwqwwwqxwWwwwwwxWxppppPbbbbccbbbbbbcccccccc.......',
        'wWwWwqxwwqxwwwwwwwwwbbbbppbccbBbbbccbbb..j..jj.j.....',
        'wwWwxqwwwqwWwwwWwbbbBcbccBbbbbbbbcBcccc.jjjjjjjjj.jj.',
        'wwwxwqwwwqwwwwbbbbbbBbcbbBcbcBcbBbb..................',
        'BBBwwwqxqwwwBbbbbbcccbbbbBbBbbbcccc..................',
        'BccbwwqwqwwccccbcbbccbbBbbbbbBc......................',
        '..fffxqwqwwxfF.bBbbbbbbBBbbbcbb......................',
        '...f..qgqwffff.cccccccccccccccc......................',
        '.......q.gffffg..BBB......BBB........................',
        '.......q.....f...bbb......bbB........................',
        '.................bbb......Bbc........................',
        '.................ccc......ccc........................',
        '................BBBBB.....BBBBB......................',
        '................bbBbb.....bBbcB......................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................',
        '.....................................................'
      ]
    ]
  },
  wither: {
    palette: { b: '#323238', B: '#4e4e57', c: '#222226', s: '#3d3d44', S: '#575760', q: '#2a2a2f', e: '#e8e8f2', d: '#0f0f11', t: '#6a6a74' },
    frames: [
      [
        '...........BBBBBBBBBB...........',
        '...........bbcbbbbbbc...........',
        '...........bBbcbcbccb...........',
        '...........bbddbBddcb...........',
        'BBBBBBBB...bceeBbeebB...........',
        'bbcbbcBB...bbbccbBcbb...BBBBBBBB',
        'cdbbBBdb...bcbBcBbbbb...bbbbbbbb',
        'bebBbbeb...bbtdtdtdbB...bdbBbbdB',
        'bbBbbbbb...bbbbbbbbbB...bebBbbeb',
        'BBddddbb...cccccccccc...bbbbcccb',
        'bccbbbbb................cbddddBB',
        'cccccccc................BBbbBbcb',
        '..ssss..................cccccccc',
        'SSqqqqSSSSSSSSSSSSSSSSSSSSssssSS',
        'ssqssqssqSsssssSsssSsqssssqqqqSS',
        'qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqq',
        '..............SSSS..............',
        '..............sqss..............',
        '........BBBBBBBBBBBBBBBB........',
        '........bbbbbbbbcbbbcbbc........',
        '..............qsss..............',
        '.........BBBBBBBBBBBBBB.........',
        '.........bbbbbbcbcbbbbc.........',
        '..............ssSs..............',
        '...........BBBBBBBBBB...........',
        '...........bbbbBbBbbb...........',
        '..............SSss..............',
        '..............qqqq..............',
        '.............SSSS...............',
        '.............ssss...............',
        '.............qqqq...............',
        '.............SS.................',
        '.............ss.................',
        '.............qq.................'
      ],
      [
        '...........BBBBBBBBBB...........',
        '...........bbcbbbbbbc...........',
        '...........bBbcbcbccb...........',
        '...........bbddbBddcb...........',
        '...........bceeBbeebB...BBBBBBBB',
        'BBBBBBBB...bbbccbBcbb...cbBbbbcB',
        'ccbbBBBb...bcbBcBbbbb...bdbbbbdb',
        'bdbBbbdb...bbtdtdtdbB...bebBbbeB',
        'beBbbbeb...bbbbbbbbbB...bBbBbbbb',
        'BBbbbbbb...cccccccccc...bbddddcb',
        'bcddddbb................cbbcccBB',
        'bcccbbbb................cccccccc',
        'cccccccc..................qSss..',
        'SSssssSSSSSSSSSSSSSSSSSSSSqqqqSS',
        'ssqqqqssqSsssssSsssSsqssssssssSS',
        'qqqqqqqqqqqqqqqqqqqqqqqqqqqqqqqq',
        '..............SSSS..............',
        '..............sqss..............',
        '........BBBBBBBBBBBBBBBB........',
        '........bbbbbbbbcbbbcbbc........',
        '..............qsss..............',
        '.........BBBBBBBBBBBBBB.........',
        '.........bbbbbbcbcbbbbc.........',
        '..............ssSs..............',
        '...........BBBBBBBBBB...........',
        '...........bbbbBbBbbb...........',
        '..............SSss..............',
        '..............qqqq..............',
        '...............SSSS.............',
        '...............sssS.............',
        '...............qqqq.............',
        '.................SS.............',
        '.................qs.............',
        '.................qq.............'
      ]
    ]
  }
};

function sceneBossHtml(id) {
  var boss = SCENE_BOSSES[id];
  return '<div class="scene-boss scene-boss-' + id + '" style="--n:' + boss.frames.length + '">'
    + boss.frames.map(function(rows, i) {
      return pixelSvg(rows, boss.palette, 'scene-boss-frame').replace('<svg ', '<svg style="--i:' + i + '" ');
    }).join('')
    + '</div>';
}

(function paintSceneBosses() {
  var html = sceneBossHtml('dragon') + sceneBossHtml('wither');
  var slots = document.querySelectorAll('.scene-bosses');
  for (var i = 0; i < slots.length; i++) {
    slots[i].innerHTML = html;
  }
})();

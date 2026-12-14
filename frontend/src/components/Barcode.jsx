// Minimal EAN-13 SVG renderer (no external dependency).
const L = ['0001101', '0011001', '0010011', '0111101', '0100011', '0110001', '0101111', '0111011', '0110111', '0001011']
const G = L.map((c) => [...c].reverse().map((b) => (b === '0' ? '1' : '0')).join(''))
const R = L.map((c) => [...c].map((b) => (b === '0' ? '1' : '0')).join(''))
const PARITY = ['LLLLLL', 'LLGLGG', 'LLGGLG', 'LLGGGL', 'LGLLGG', 'LGGLLG', 'LGGGLL', 'LGLGLG', 'LGLGGL', 'LGGLGL']

export function ean13Bits(code) {
  if (!/^\d{13}$/.test(code)) return null
  const d = [...code].map(Number)
  const sum = d.slice(0, 12).reduce((s, n, i) => s + n * (i % 2 ? 3 : 1), 0)
  if ((10 - (sum % 10)) % 10 !== d[12]) return null
  let bits = '101'
  for (let i = 1; i <= 6; i++) bits += (PARITY[d[0]][i - 1] === 'L' ? L : G)[d[i]]
  bits += '01010'
  for (let i = 7; i <= 12; i++) bits += R[d[i]]
  return bits + '101'
}

export default function Barcode({ code, height = 48, module = 1.6 }) {
  const bits = ean13Bits(code)
  if (!bits) return <span className="font-mono text-xs">{code}</span>
  const width = (bits.length + 14) * module
  return (
    <svg role="img" aria-label={`Barcode ${code}`} width={width} height={height + 14} viewBox={`0 0 ${width} ${height + 14}`}>
      <rect width={width} height={height + 14} fill="#fff" />
      {[...bits].map((b, i) =>
        b === '1' ? <rect key={i} x={(i + 7) * module} y={0} width={module} height={height} fill="#000" /> : null,
      )}
      <text x={width / 2} y={height + 12} textAnchor="middle" fontSize="11" fontFamily="monospace">
        {code}
      </text>
    </svg>
  )
}

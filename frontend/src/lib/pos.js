// Pure POS helpers (cart state, payment checks). Totals shown to the cashier always come from the server quote.

export const newKey = () =>
  globalThis.crypto?.randomUUID?.().replaceAll('-', '') ?? `${Date.now().toString(36)}${Math.random().toString(36).slice(2)}`

export function lineFromVariant(v) {
  return {
    variant_id: v.id,
    product_id: v.product_id,
    name: v.product_name ?? v.name,
    size: v.size,
    color: v.color,
    sku: v.sku,
    price: v.price,
    quantity: 1,
    discount: { type: 'percent', value: '' },
  }
}

/** Add a variant to the cart, or bump its quantity if it is already there. */
export function addToCart(cart, v) {
  const i = cart.findIndex((l) => l.variant_id === v.id)
  if (i === -1) return [...cart, lineFromVariant(v)]
  return cart.map((l, j) => (j === i ? { ...l, quantity: Number(l.quantity) + 1 } : l))
}

/** Swap a line to another size/colour of the same product (merging if that variant is already in the cart). */
export function swapVariant(cart, index, v) {
  const existing = cart.findIndex((l, j) => j !== index && l.variant_id === v.id)
  if (existing !== -1) {
    const qty = Number(cart[index].quantity)
    return cart
      .map((l, j) => (j === existing ? { ...l, quantity: Number(l.quantity) + qty } : l))
      .filter((_, j) => j !== index)
  }
  return cart.map((l, j) => (j === index ? { ...lineFromVariant(v), quantity: l.quantity, discount: l.discount } : l))
}

const disc = (d) => (d && d.value !== '' && Number(d.value) > 0 ? { type: d.type, value: String(d.value) } : undefined)

export function cartRequest(cart, billDiscount) {
  return {
    lines: cart.map((l) => ({ variant_id: l.variant_id, quantity: String(l.quantity), ...(disc(l.discount) ? { discount: disc(l.discount) } : {}) })),
    ...(disc(billDiscount) ? { bill_discount: disc(billDiscount) } : {}),
  }
}

const r2 = (n) => Math.round(n * 100) / 100

/** Check split payments against the amount due (mirrors the server rules; the server re-checks). */
export function paymentSummary(payments, due) {
  const amt = (p) => (Number.isFinite(Number(p.amount)) ? Number(p.amount) : 0)
  const cash = r2(payments.filter((p) => p.method === 'cash').reduce((s, p) => s + amt(p), 0))
  const other = r2(payments.filter((p) => p.method !== 'cash').reduce((s, p) => s + amt(p), 0))
  const paid = r2(cash + other)
  const errors = []
  if (payments.some((p) => !(amt(p) > 0))) errors.push('Every payment needs an amount above zero.')
  if (other > due) errors.push('UPI/card cannot be more than the amount due; give change only from cash.')
  if (payments.some((p) => p.method === 'upi' && !p.confirmed)) errors.push('Confirm each UPI payment was received in the UPI app.')
  if (paid < due) errors.push(`₹${r2(due - paid).toFixed(2)} still to collect.`)
  return { cash, other, paid, remaining: Math.max(0, r2(due - paid)), change: Math.max(0, r2(paid - due)), errors, ok: errors.length === 0 }
}

/** UPI deep link encoded in the QR. Displaying it is NOT proof of payment. */
export function upiLink({ upiId, payee, amount, note }) {
  const p = new URLSearchParams({ pa: upiId, pn: payee, am: Number(amount).toFixed(2), cu: 'INR', tn: note })
  return `upi://pay?${p.toString()}`
}

// Stock transfers between stores (multi-store Phase 2): labels and form checks shared by the pages and tests.

export const TRANSFER_STATUS = {
  draft: ['Draft', 'slate'],
  submitted: ['Awaiting approval', 'amber'],
  approved: ['Approved', 'blue'],
  rejected: ['Rejected', 'red'],
  dispatched: ['In transit', 'blue'],
  partially_received: ['Partially received', 'amber'],
  received: ['Received', 'green'],
  cancelled: ['Cancelled', 'slate'],
  closed_short: ['Closed short', 'slate'],
}

export const DIRECTIONS = [
  { value: '', label: 'To and from this store' },
  { value: 'outgoing', label: 'Outgoing' },
  { value: 'incoming', label: 'Incoming' },
]

/** A transfer needs a source and a destination location in two different stores, and whole, positive quantities. */
export function validateTransfer(f, lines, directory = []) {
  if (!f.from_location_id) return 'Choose the location the stock comes from.'
  if (!f.to_location_id) return 'Choose the location the stock goes to.'
  const storeOf = (id) => directory.find((s) => s.locations.some((l) => String(l.id) === String(id)))?.id
  if (directory.length && storeOf(f.from_location_id) === storeOf(f.to_location_id))
    return 'Both locations are in the same store: use Move on the Stock page instead (no approval needed).'
  if (!lines.length) return 'Add at least one item.'
  for (const l of lines) {
    const q = Number(l.quantity)
    if (l.quantity === '' || !(q > 0)) return `${l.sku}: quantity must be more than zero.`
    if (l.unit !== 'm' && !Number.isInteger(q)) return `${l.sku}: whole numbers only.`
  }
  return ''
}

/** What can be received now: a reference, a date and no more than is still in transit per line. */
export function validateTransferReceipt(f, lines) {
  if (!f.delivery_reference.trim()) return 'Enter the delivery reference (delivery note / challan number).'
  if (!f.received_date) return 'Enter the received date.'
  const sent = lines.filter((l) => Number(l.quantity) > 0)
  if (!sent.length) return 'Enter a received quantity for at least one item.'
  for (const l of sent) {
    if (Number(l.quantity) > Number(l.in_transit)) return `${l.sku}: more than the ${Number(l.in_transit)} still in transit.`
    if (l.unit !== 'm' && !Number.isInteger(Number(l.quantity))) return `${l.sku}: whole numbers only.`
  }
  return ''
}

import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import { PasswordInput } from '../components/ui.jsx'
import { mockApi, renderApp, USERS } from '../test/utils.jsx'
import { validateProfile } from './Profile.jsx'

function Harness() {
  const [v, setV] = useState('')
  return <PasswordInput label="New password (optional)" value={v} onChange={(e) => setV(e.target.value)} />
}

describe('PasswordInput', () => {
  it('is hidden by default and toggles by mouse and keyboard without changing the value', async () => {
    render(<Harness />)
    const input = screen.getByLabelText('New password (optional)')
    expect(input).toHaveAttribute('type', 'password')
    await userEvent.type(input, 's3cret pass')
    const show = screen.getByRole('button', { name: 'Show new password' })
    expect(show).toHaveAttribute('type', 'button') // never submits a form
    expect(show).toHaveAttribute('aria-pressed', 'false')
    await userEvent.click(show)
    expect(input).toHaveAttribute('type', 'text')
    expect(input).toHaveValue('s3cret pass')
    // keyboard: Tab reaches the toggle, Enter and Space both work
    input.focus()
    await userEvent.tab()
    expect(screen.getByRole('button', { name: 'Hide new password' })).toHaveFocus()
    await userEvent.keyboard('{Enter}')
    expect(input).toHaveAttribute('type', 'password')
    await userEvent.keyboard(' ')
    expect(input).toHaveAttribute('type', 'text')
    expect(input).toHaveValue('s3cret pass')
  })
})

describe('every password field has its own toggle', () => {
  it('profile: current, new and confirm toggle independently and the change still submits', async () => {
    const calls = mockApi({ 'GET /auth/me': [200, USERS.cashier], 'POST /auth/change-password': [204] })
    renderApp('/profile', { as: 'cashier' })
    const cur = await screen.findByLabelText('Current password')
    await userEvent.type(cur, 'password123')
    await userEvent.type(screen.getByLabelText('New password'), 'newpass123')
    await userEvent.type(screen.getByLabelText('Confirm new password'), 'newpass123')
    await userEvent.click(screen.getByRole('button', { name: 'Show current password' }))
    expect(cur).toHaveAttribute('type', 'text')
    expect(screen.getByLabelText('New password')).toHaveAttribute('type', 'password')
    expect(screen.getByLabelText('Confirm new password')).toHaveAttribute('type', 'password')
    expect(screen.getByRole('button', { name: 'Show new password' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Show confirm new password' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Update password' }))
    expect(await screen.findByText('Password changed.')).toBeInTheDocument()
    expect(calls.at(-1).body).toEqual({ current_password: 'password123', new_password: 'newpass123' })
  })

  it('user management: the password field in the add-user dialog has a toggle', async () => {
    mockApi({ 'GET /auth/me': [200, USERS.admin], 'GET /users': [200, [USERS.admin]] })
    renderApp('/users', { as: 'admin' })
    await userEvent.click(await screen.findByRole('button', { name: /add user/i }))
    const dialog = screen.getByRole('dialog', { name: 'Add user' })
    const pw = within(dialog).getByLabelText('Password')
    expect(pw).toHaveAttribute('type', 'password')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Show password' }))
    expect(pw).toHaveAttribute('type', 'text')
  })
})

describe('validateProfile', () => {
  it('matches the backend rules', () => {
    expect(validateProfile({ username: 'asha.k', full_name: 'Asha K' })).toEqual({})
    expect(validateProfile({ username: 'ab', full_name: 'x' }).username).toMatch(/3–50/)
    expect(validateProfile({ username: 'has space', full_name: 'x' }).username).toBeTruthy()
    expect(validateProfile({ username: 'x'.repeat(51), full_name: 'x' }).username).toBeTruthy()
    expect(validateProfile({ username: 'okay', full_name: '   ' }).full_name).toBe('Full name is required.')
    expect(validateProfile({ username: 'okay', full_name: 'x'.repeat(121) }).full_name).toBe('At most 120 characters.')
  })
})

describe('self-service profile details', () => {
  it('saves only username and full name, and shows the new names everywhere at once', async () => {
    const updated = { ...USERS.cashier, username: 'kavya.s', full_name: 'Kavya Shah' }
    const calls = mockApi({ 'GET /auth/me': [200, USERS.cashier], 'PATCH /auth/me': [200, updated] })
    renderApp('/profile', { as: 'cashier' })
    const username = await screen.findByLabelText('Username')
    expect(username).toHaveValue('cashier')
    expect(screen.getAllByText('Kavya Cashier').length).toBeGreaterThan(0)
    await userEvent.clear(username)
    await userEvent.type(username, ' kavya.s ')
    await userEvent.clear(screen.getByLabelText('Full name'))
    await userEvent.type(screen.getByLabelText('Full name'), 'Kavya Shah')
    await userEvent.click(screen.getByRole('button', { name: 'Save profile' }))
    expect(await screen.findByText('Profile saved. Sign in with “kavya.s” from now on.')).toBeInTheDocument()
    const patch = calls.find((c) => c.method === 'PATCH')
    expect(patch.path).toBe('/auth/me')
    expect(patch.body).toEqual({ username: 'kavya.s', full_name: 'Kavya Shah' }) // no role, id or status
    expect(screen.queryByText('Kavya Cashier')).not.toBeInTheDocument() // sidebar and header updated
    expect(screen.getAllByText('Kavya Shah').length).toBeGreaterThan(0)
    expect(screen.getByText(/Kavya Shah · kavya.s · cashier/)).toBeInTheDocument()
  })

  it('validates before sending', async () => {
    const calls = mockApi({ 'GET /auth/me': [200, USERS.manager] })
    renderApp('/profile', { as: 'manager' })
    await userEvent.clear(await screen.findByLabelText('Username'))
    await userEvent.type(screen.getByLabelText('Username'), 'no spaces')
    await userEvent.clear(screen.getByLabelText('Full name'))
    await userEvent.click(screen.getByRole('button', { name: 'Save profile' }))
    expect(screen.getByText('3–50 letters, digits, dot, dash or underscore.')).toBeInTheDocument()
    expect(screen.getByText('Full name is required.')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false)
  })

  it('shows a taken username and keeps the current names', async () => {
    mockApi({ 'GET /auth/me': [200, USERS.manager], 'PATCH /auth/me': [409, { detail: 'Username already exists' }] })
    renderApp('/profile', { as: 'manager' })
    await userEvent.clear(await screen.findByLabelText('Username'))
    await userEvent.type(screen.getByLabelText('Username'), 'ADMIN')
    await userEvent.click(screen.getByRole('button', { name: 'Save profile' }))
    expect(await screen.findByText('This username is already taken.')).toBeInTheDocument()
    expect(screen.getByText(/Manoj Manager · manager · manager/)).toBeInTheDocument()
  })

  it('does not send a request when nothing changed', async () => {
    const calls = mockApi({ 'GET /auth/me': [200, USERS.manager] })
    renderApp('/profile', { as: 'manager' })
    await userEvent.click(await screen.findByRole('button', { name: 'Save profile' }))
    expect(screen.getByText('No changes to save.')).toBeInTheDocument()
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false)
  })
})

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

function menuButtons() {
  return [...document.querySelectorAll('.row-menu-panel button')]
}

async function openMenu(wrapper, idx = 0) {
  await wrapper.findAll('.row-menu > .icon-btn')[idx].trigger('click')
  await flushPromises()
}

afterEach(() => {
  document.querySelectorAll('.row-menu-panel').forEach((el) => el.remove())
})

const { apiMock } = vi.hoisted(() => ({
  apiMock: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    del: vi.fn(),
  },
}))

vi.mock('@/api/client', () => ({ api: apiMock }))
vi.mock('@/components/AppShell.vue', () => ({
  default: { template: '<div><slot /></div>' },
}))
vi.mock('jsbarcode', () => ({ default: vi.fn() }))
vi.mock('qrcode-generator', () => ({
  default: () => ({ addData: vi.fn(), make: vi.fn(), createSvgTag: () => '' }),
}))
vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))

import BillsView from '@/views/BillsView.vue'

const bills = [
  {
    id: 1,
    status: 'paga',
    reference: 'Energia',
    suplyer: null,
    supplier_name: 'CEMIG',
    category: 'Despesas',
    due_date: '2026-08-01',
    payday: '2026-08-01',
    value: 100,
    bar_code: null,
    pix_key: null,
    obs: null,
    date_from_add: '2026-07-01T10:00:00',
  },
  {
    id: 2,
    status: 'vencida',
    reference: 'Água',
    suplyer: null,
    supplier_name: 'COPASA',
    category: null,
    due_date: '2026-08-10',
    payday: null,
    value: 50.5,
    bar_code: null,
    pix_key: 'key',
    obs: 'obs',
    date_from_add: '2026-07-01T10:00:00',
  },
]

const payload = {
  today: '2026-08-21',
  stats: { open: 150.5, overdue: 50.5, paid_month: 100, total: 2 },
  account_groups: [
    { label: 'Despesas', accounts: [{ id: 1, name: 'Água e Luz', type: 'despesa' }] },
  ],
  bills,
}

const bill = (id, reference, due_date, value, extra = {}) => ({
  id,
  reference,
  due_date,
  value,
  status: 'pendente',
  payday: null,
  date_from_add: '2026-07-01T10:00:00',
  ...extra,
})

const text = (el) => el.text().replace(/\s+/g, ' ')
const tabButton = (wrapper, i) => wrapper.findAll('.bills-tabs button')[i]

describe('BillsView', () => {
  beforeEach(() => {
    apiMock.get.mockReset()
    apiMock.post.mockReset()
    apiMock.put.mockReset()
    apiMock.del.mockReset()
    apiMock.get.mockResolvedValue(payload)
  })

  it('abre em "A pagar", com as pagas em aba própria', async () => {
    const wrapper = mount(BillsView)
    await flushPromises()

    expect(apiMock.get).toHaveBeenCalledWith('/bills')
    expect(wrapper.find('h1').text()).toBe('Contas a pagar')
    expect(wrapper.findAll('.bill-row')).toHaveLength(1)
    expect(text(wrapper.find('.bill-row'))).toContain('Água')
    expect(text(wrapper.find('.bill-row'))).toContain('COPASA')
    expect(text(wrapper.find('.bill-row'))).toContain('Vencida há 11 dias')

    await tabButton(wrapper, 1).trigger('click')
    expect(wrapper.findAll('.bill-row')).toHaveLength(1)
    expect(text(wrapper.find('.bill-row'))).toContain('Energia')
    expect(wrapper.find('.bill-pay').exists()).toBe(false)
    expect(text(wrapper.find('.bill-group-head'))).toContain('Agosto de 2026')
  })

  it('agrupa por vencimento com o total de cada grupo', async () => {
    apiMock.get.mockResolvedValue({
      ...payload,
      bills: [
        bill(1, 'Longe', '2026-08-29', 5),
        bill(2, 'Hoje', '2026-08-21', 10),
        bill(3, 'Ontem', '2026-08-20', 20.1),
        bill(4, 'Antiga', '2026-08-01', 30.2),
        bill(5, 'Amanhã', '2026-08-22', 40),
        bill(6, 'Sétimo dia', '2026-08-28', 50),
        bill(7, 'Sem data', null, 60),
      ],
    })
    const wrapper = mount(BillsView)
    await flushPromises()

    const groups = wrapper.findAll('.bill-group').map((g) => ({
      label: g.find('h2').text(),
      total: text(g.find('.bill-group-head strong')),
      rows: g.findAll('.bill-title').map((r) => r.text()),
    }))
    expect(groups).toEqual([
      { label: 'Vencidas', total: 'R$ 50,30', rows: ['Antiga', 'Ontem'] },
      { label: 'Vence hoje', total: 'R$ 10,00', rows: ['Hoje'] },
      { label: 'Próximos 7 dias', total: 'R$ 90,00', rows: ['Amanhã', 'Sétimo dia'] },
      { label: 'Mais adiante', total: 'R$ 5,00', rows: ['Longe'] },
      { label: 'Sem vencimento', total: 'R$ 60,00', rows: ['Sem data'] },
    ])
    expect(wrapper.text()).toContain('Venceu ontem')
    expect(wrapper.text()).toContain('Vence amanhã')
    // hoje + próximos 7 dias
    expect(text(wrapper.findAll('.stat-card')[2])).toContain('R$ 100,00')
  })

  it('menu ⋮ só oferece marcar como paga nas contas em aberto', async () => {
    const wrapper = mount(BillsView)
    await flushPromises()

    await openMenu(wrapper, 0)
    expect(menuButtons().map((b) => b.textContent.trim())).toEqual([
      'Ver detalhes',
      'Editar',
      'Marcar como paga',
      'Excluir',
    ])
    await openMenu(wrapper, 0) // fecha

    await tabButton(wrapper, 1).trigger('click')
    await openMenu(wrapper, 0)
    expect(menuButtons().map((b) => b.textContent.trim())).toEqual([
      'Ver detalhes',
      'Editar',
      'Excluir',
    ])
  })

  it('busca avisa quando o resultado está na outra aba', async () => {
    const wrapper = mount(BillsView)
    await flushPromises()
    await wrapper.find('.search-box input').setValue('cemig')

    expect(wrapper.findAll('.bill-row')).toHaveLength(0)
    expect(text(tabButton(wrapper, 1))).toBe('Pagas 1')
    expect(wrapper.text()).toContain('A busca encontrou resultados em Pagas')
  })

  it('paga direto pela linha e a conta vai para Pagas', async () => {
    const paid = { ...bills[1], status: 'paga', payday: '2026-08-21T10:00:00' }
    apiMock.post.mockResolvedValue({ ...payload, bills: [bills[0], paid] })
    const wrapper = mount(BillsView)
    await flushPromises()

    await wrapper.find('.bill-pay').trigger('click')
    await flushPromises()
    const payModal = wrapper.find('#pay-modal')
    expect(payModal.classes()).toContain('is-open')
    expect(payModal.text()).toContain('50,50')

    await wrapper.find('#pay-save-button').trigger('click')
    await flushPromises()
    expect(apiMock.post).toHaveBeenCalledWith('/bills/2/pay')
    expect(payModal.classes()).not.toContain('is-open')
    expect(wrapper.text()).toContain('Nada a pagar')
    expect(text(tabButton(wrapper, 1))).toBe('Pagas 2')
  })

  it('cadastra conta enviando status no payload', async () => {
    apiMock.post.mockResolvedValue(payload)
    const wrapper = mount(BillsView)
    await flushPromises()

    await wrapper.find('.page-header .btn-brand').trigger('click')
    await flushPromises()

    await wrapper.find('#bill_value').setValue('50,00')
    await wrapper.find('#bill_due').setValue('2026-09-01')
    await wrapper.find('#bill_reference').setValue('Internet')
    await wrapper.find('#bill_status').setValue(true)
    await wrapper.find('.modal-form').trigger('submit')
    await flushPromises()

    expect(apiMock.post).toHaveBeenCalledWith(
      '/bills',
      expect.objectContaining({
        value: '50',
        due_date: '2026-09-01',
        reference: 'Internet',
        status: true,
      })
    )
  })

  it('edita conta chamando PUT', async () => {
    apiMock.put.mockResolvedValue(payload)
    const wrapper = mount(BillsView)
    await flushPromises()

    await openMenu(wrapper, 0)
    menuButtons()
      .find((b) => b.textContent.trim().startsWith('Editar'))
      .click()
    await flushPromises()
    await flushPromises()

    expect(wrapper.find('.modal.is-open').text()).toContain('Editar conta')
    expect(wrapper.find('#bill_value').element.value).toBe('50,50')
    await wrapper.find('.modal-form').trigger('submit')
    await flushPromises()

    expect(apiMock.put).toHaveBeenCalledWith(
      '/bills/2',
      expect.objectContaining({ value: '50.5', status: false, reference: 'Água' })
    )
  })
})

import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

const { apiMock, routerPush } = vi.hoisted(() => ({
  apiMock: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    del: vi.fn(),
  },
  routerPush: vi.fn(),
}))

vi.mock('@/api/client', () => ({ api: apiMock }))
vi.mock('@/components/AppShell.vue', () => ({
  default: { template: '<div><slot /></div>' },
}))
vi.mock('@/views/SaleEditModal.vue', () => ({
  default: { template: '<div />' },
}))
vi.mock('@/views/SaleReceiptModal.vue', () => ({
  default: {
    props: ['sale'],
    template: '<div class="sale-receipt-stub">RECEIPT #{{ sale.id }} ({{ sale.kind }})</div>',
  },
}))
vi.mock('element-plus', () => ({
  ElMessage: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: routerPush }),
}))
vi.mock('@/utils/danfe', () => ({ printDanfe: vi.fn() }))

import SalesView from '@/views/SalesView.vue'
import { ElMessage } from 'element-plus'

const payload = {
  today: '2026-08-21',
  caixa: { open: true, opened_at: '2026-08-21 08:00:00' },
  pagination: { page: 1, per_page: 20, total: 3, pages: 1 },
  status_counts: { todas: 3, ativas: 2, canceladas: 1 },
  caixa_summary: { total: 50, count: 1, days: 1, avg: 50 },
  periods: {
    hoje: { total: 150, count: 2, days: 1, avg: 150 },
    '7d': { total: 150, count: 2, days: 1, avg: 150 },
    mes: { total: 150, count: 2, days: 1, avg: 150 },
    mes_anterior: { total: 0, count: 0, days: 0, avg: 0 },
  },
  sales: [
    {
      kind: 'pdv',
      id: 10,
      date: '2026-08-21',
      total: 50,
      obs: null,
      time: '14:30',
      items: [
        { name: 'Doces', quantity: 2 },
        { name: 'Refri', quantity: 1 },
        { name: 'Salgado', quantity: 1 },
        { name: 'Suco', quantity: 1 },
      ],
      payment: 'Dinheiro',
      cancelled: false,
      in_caixa: true,
    },
    {
      kind: 'manual',
      id: 5,
      date: '2026-08-20',
      total: 100,
      obs: 'Feira',
      time: null,
      items: [],
      payment: null,
      cancelled: false,
      in_caixa: false,
    },
    {
      kind: 'pdv',
      id: 7,
      date: '2026-08-19',
      total: 30,
      obs: null,
      time: '10:00',
      items: [{ name: 'Cancelado', quantity: 1 }],
      payment: 'PIX',
      cancelled: true,
      in_caixa: true,
    },
  ],
}

function salesResponse(url) {
  const u = new URL(String(url), 'http://x')
  const status = u.searchParams.get('status')
  const q = (u.searchParams.get('q') || '').toLowerCase()
  let sales = payload.sales
  if (status === 'ativas') sales = sales.filter((s) => !s.cancelled)
  if (status === 'canceladas') sales = sales.filter((s) => s.cancelled)
  if (q) {
    sales = sales.filter((s) =>
      [String(s.id), (s.obs || '').toLowerCase(), (s.payment || '').toLowerCase()]
        .join(' ')
        .includes(q)
    )
  }
  return { ...payload, sales }
}

function withFiscal(saleId, fiscal) {
  return (url) => {
    if (String(url) === '/fiscal/pendentes') {
      return Promise.resolve({ count: 0, documents: [] })
    }
    const base = salesResponse(url)
    return Promise.resolve({
      ...base,
      sales: base.sales.map((sale) =>
        sale.kind === 'pdv' && sale.id === saleId ? { ...sale, fiscal } : sale
      ),
    })
  }
}

function mountView() {
  return mount(SalesView, {
    global: {
      stubs: { 'router-link': true },
    },
  })
}

describe('SalesView', () => {
  beforeEach(() => {
    apiMock.get.mockReset()
    apiMock.post.mockReset()
    apiMock.put.mockReset()
    apiMock.del.mockReset()
    routerPush.mockReset()
    apiMock.get.mockImplementation((url) => Promise.resolve(salesResponse(url)))
  })

  afterEach(() => {
    // garante que um teste com timers falsos não contamine os próximos
    vi.useRealTimers()
  })

  it('lista vendas com header, id, valor, itens e ações', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.find('.sales-list-header').text()).toContain('Valor')
    expect(wrapper.find('.sales-list-header').text()).toContain('Origem')
    const rows = wrapper.findAll('.sale-row')
    expect(rows.length).toBe(3)
    expect(rows[0].text()).toContain('#10')
    expect(rows[0].text()).toContain('50,00')
    expect(rows[0].text()).toContain('2x Doces')
    expect(rows[0].findAll('.sale-actions .icon-btn').length).toBe(3)
    expect(rows[1].text()).toContain('#5')
    expect(rows[1].text()).toContain('Sem itens')
  })

  it('marca a venda cancelada com estilo e sem editar/cancelar', async () => {
    const wrapper = mountView()
    await flushPromises()

    const cancelledRow = wrapper.findAll('.sale-row')[2]
    expect(cancelledRow.classes()).toContain('is-cancelled')
    expect(cancelledRow.text()).toContain('Cancelada')
    // só o imprimir fica visível (1 ação)
    expect(cancelledRow.findAll('.sale-actions .icon-btn').length).toBe(1)
  })

  it('filtra vendas ativas e canceladas', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.findAll('.sale-row').length).toBe(3) // Todas

    const buttons = wrapper.findAll('.sales-filter button')
    await buttons[1].trigger('click') // Ativas
    await flushPromises()
    const active = wrapper.findAll('.sale-row')
    expect(active.length).toBe(2)
    expect(active.every((row) => !row.classes().includes('is-cancelled'))).toBe(true)

    await buttons[2].trigger('click') // Canceladas
    await flushPromises()
    const cancelled = wrapper.findAll('.sale-row')
    expect(cancelled.length).toBe(1)
    expect(cancelled[0].classes()).toContain('is-cancelled')
  })

  it('valores do topo começam ocultos e o olho revela', async () => {
    const wrapper = mountView()
    await flushPromises()

    let cards = wrapper.findAll('.stat-card .stat-value')
    expect(cards[0].text()).toBe('R$ ••••')
    expect(wrapper.find('.sale-value').text()).toContain('50,00')

    await wrapper.find('.eye-toggle').trigger('click')
    await flushPromises()

    cards = wrapper.findAll('.stat-card .stat-value')
    expect(cards[0].text()).not.toBe('R$ ••••')
    expect(wrapper.find('.sale-value').text()).toContain('50,00')
  })

  it('cabeçalho com CTA Abrir PDV e KPIs com dicas', async () => {
    const wrapper = mountView()
    await flushPromises()

    const cta = wrapper.find('.page-header .btn-brand')
    expect(cta.exists()).toBe(true)
    expect(cta.attributes('to')).toBe('/pdv')
    expect(wrapper.findAll('.stat-card').length).toBe(4)
    expect(wrapper.findAll('.stat-card .icon-tile').length).toBe(4)
    await wrapper.find('.eye-toggle').trigger('click')
    await flushPromises()
    expect(wrapper.text()).toContain('ticket médio')
  })

  it('avulsa começa recolhida e expande ao clicar', async () => {
    const wrapper = mountView()
    await flushPromises()

    const head = wrapper.find('.sales-collapse-head')
    expect(head.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('.sales-collapse-body.open').exists()).toBe(false)

    await head.trigger('click')
    await flushPromises()

    expect(head.attributes('aria-expanded')).toBe('true')
    expect(wrapper.find('.sales-collapse-body.open').exists()).toBe(true)
    expect(wrapper.find('#sale_total').exists()).toBe(true)
  })

  it('busca filtra por observação e contagens aparecem no filtro', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const wrapper = mountView()
    await flushPromises()

    const counts = wrapper.findAll('.sales-filter .filter-count').map((el) => el.text())
    expect(counts).toEqual(['3', '2', '1'])
    await wrapper.find('.search-box input').setValue('feira')
    vi.advanceTimersByTime(350)
    await flushPromises()

    const rows = wrapper.findAll('.sale-row')
    expect(rows.length).toBe(1)
    expect(rows[0].text()).toContain('#5')
  })

  it('itens aparecem resumidos com tooltip completo', async () => {
    const wrapper = mountView()
    await flushPromises()

    const summary = wrapper.findAll('.sale-row')[0].find('.sale-items-summary')
    expect(summary.text()).toContain('4 itens')
    expect(summary.text()).toContain('2x Doces +3')
    expect(summary.attributes('title')).toContain('2x Doces')
    expect(summary.attributes('title')).toContain('1x Suco')
  })

  it('abre o modal de recibo ao clicar em imprimir', async () => {
    const wrapper = mountView()
    await flushPromises()

    const printButtons = wrapper.findAll('.sale-actions .icon-btn')
    await printButtons[0].trigger('click')
    await flushPromises()

    const stub = wrapper.find('.sale-receipt-stub')
    expect(stub.exists()).toBe(true)
    expect(stub.text()).toContain('RECEIPT #10')

    // fecha o modal
    expect(routerPush).not.toHaveBeenCalled()
  })

  it('edita venda avulsa via PUT', async () => {
    apiMock.put.mockResolvedValue(payload)
    const wrapper = mountView()
    await flushPromises()

    const manualRow = wrapper.findAll('.sale-row')[1]
    await manualRow.findAll('.sale-actions .icon-btn')[1].trigger('click')
    await flushPromises()

    expect(wrapper.find('.modal.is-open').text()).toContain('Editar venda #5')
    await wrapper.find('#edit_total').setValue('120,00')
    await wrapper.find('.modal-form').trigger('submit')
    await flushPromises()

    expect(apiMock.put).toHaveBeenCalledWith(
      '/sales/5',
      expect.objectContaining({ total: '120', date: '2026-08-20' })
    )
  })

  it('cancela venda do PDV via dialog próprio (POST cancel)', async () => {
    apiMock.post.mockResolvedValue(payload)
    const wrapper = mountView()
    await flushPromises()

    const pdvRow = wrapper.findAll('.sale-row')[0]
    await pdvRow.findAll('.sale-actions .icon-btn')[2].trigger('click')
    await flushPromises()

    const dialog = wrapper.find('.confirm-body')
    expect(dialog.exists()).toBe(true)
    expect(dialog.text()).toContain('#10')

    await wrapper.find('.btn-danger').trigger('click')
    await flushPromises()

    expect(apiMock.post).toHaveBeenCalledWith('/sales/orders/10/cancel', {})
    expect(wrapper.find('.confirm-body').exists()).toBe(false)
  })

  it('expande os itens quando há mais de 3', async () => {
    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.find('.sale-items-expanded').exists()).toBe(false)
    await wrapper.find('.sale-items-more').trigger('click')
    await flushPromises()
    expect(wrapper.find('.sale-items-expanded').exists()).toBe(true)
    expect(wrapper.findAll('.sale-item-expanded').length).toBe(4)
  })

  it('"Caixa atual" é o padrão e filtra os KPIs do topo (exclusivo com períodos)', async () => {
    const wrapper = mountView()
    await flushPromises()

    await wrapper.find('.eye-toggle').trigger('click')
    await flushPromises()

    const toggle = wrapper.find('.caixa-filter')
    expect(toggle.exists()).toBe(true)
    expect(toggle.element.disabled).toBe(false)

    const toolbarButtons = () => wrapper.findAll('.stats-toolbar .filter-segmented button')
    const activeButtons = () =>
      toolbarButtons().filter((b) => b.classes().includes('is-active'))

    // padrão: já abre com "Caixa atual" ativo
    expect(activeButtons().length).toBe(1)
    expect(activeButtons()[0].text()).toContain('Caixa atual')

    // in_caixa e não cancelado: só o pdv #10 (50,00)
    let cards = wrapper.findAll('.stat-card .stat-value')
    expect(cards[0].text()).toContain('50,00') // total vendido no caixa
    expect(cards[1].text()).toBe('1') // nº de vendas
    expect(cards[3].text()).toContain('50,00') // média por dia
    expect(wrapper.findAll('.stat-card .stat-hint')[2].text()).toContain('desde 2026-08-21')

    // desligar o caixa volta pro período Hoje
    await toggle.trigger('click')
    await flushPromises()
    expect(wrapper.find('.caixa-filter').classes()).not.toContain('is-active')
    expect(activeButtons()[0].text()).toContain('Hoje')
    cards = wrapper.findAll('.stat-card .stat-value')
    expect(cards[0].text()).toContain('150,00') // total do período hoje
    expect(cards[1].text()).toBe('2')

    // ligar de novo
    await toggle.trigger('click')
    await flushPromises()
    expect(wrapper.find('.caixa-filter').classes()).toContain('is-active')
    cards = wrapper.findAll('.stat-card .stat-value')
    expect(cards[0].text()).toContain('50,00')

    // escolher um período desliga o caixa e mantém a escolha
    const hoje = toolbarButtons().find((b) => b.text().includes('Hoje'))
    await hoje.trigger('click')
    await flushPromises()
    expect(wrapper.find('.caixa-filter').classes()).not.toContain('is-active')
    cards = wrapper.findAll('.stat-card .stat-value')
    expect(cards[0].text()).toContain('150,00')
  })

  it('sem caixa aberto começa em Hoje e o botão fica desabilitado', async () => {
    apiMock.get.mockResolvedValue({ ...payload, caixa: { open: false, opened_at: null } })
    const wrapper = mountView()
    await flushPromises()

    const toggle = wrapper.find('.caixa-filter')
    expect(toggle.element.disabled).toBe(true)
    expect(toggle.attributes('title')).toContain('Nenhum caixa aberto')

    const active = wrapper
      .findAll('.stats-toolbar .filter-segmented button')
      .filter((b) => b.classes().includes('is-active'))
    expect(active.length).toBe(1)
    expect(active[0].text()).toContain('Hoje')
  })

  it('permite escolher um período personalizado e filtra o histórico', async () => {
    const wrapper = mountView()
    await flushPromises()

    const custom = wrapper
      .findAll('.stats-toolbar .filter-segmented button')
      .find((b) => b.text().includes('Personalizado'))
    await custom.trigger('click')
    await flushPromises()

    expect(wrapper.find('.custom-range').exists()).toBe(true)
    const inputs = wrapper.findAll('.custom-range input')
    expect(inputs).toHaveLength(2)
    await inputs[0].setValue('2026-08-01')
    await inputs[1].setValue('2026-08-15')

    await wrapper.find('.custom-range .btn').trigger('click')
    await flushPromises()

    const calls = apiMock.get.mock.calls
      .map((call) => String(call[0]))
      .filter((url) => url.startsWith('/sales?'))
    expect(calls.length).toBeGreaterThan(1)
    expect(calls.at(-1)).toContain('start=2026-08-01')
    expect(calls.at(-1)).toContain('end=2026-08-15')

    // botão fica ativo e o painel continua aberto pra ajustes
    expect(
      wrapper
        .findAll('.stats-toolbar .filter-segmented button')
        .find((b) => b.text().includes('Personalizado'))
        .classes()
    ).toContain('is-active')
    expect(wrapper.find('.custom-range').exists()).toBe(true)
  })

  it('avisa quando o período personalizado está invertido', async () => {
    const wrapper = mountView()
    await flushPromises()

    const custom = wrapper
      .findAll('.stats-toolbar .filter-segmented button')
      .find((b) => b.text().includes('Personalizado'))
    await custom.trigger('click')
    await flushPromises()

    const inputs = wrapper.findAll('.custom-range input')
    await inputs[0].setValue('2026-08-20')
    await inputs[1].setValue('2026-08-10')
    const before = apiMock.get.mock.calls.length

    await wrapper.find('.custom-range .btn').trigger('click')
    await flushPromises()

    expect(ElMessage.warning).toHaveBeenCalledWith(
      expect.stringContaining('data inicial')
    )
    expect(apiMock.get.mock.calls.length).toBe(before)
  })


  it('olho fecha sozinho 10s depois de revelar os valores', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const wrapper = mountView()
    await flushPromises()

    const firstValue = () => wrapper.findAll('.stat-card .stat-value')[0].text()
    expect(firstValue()).toBe('R$ ••••')

    await wrapper.find('.eye-toggle').trigger('click')
    await flushPromises()
    expect(firstValue()).not.toBe('R$ ••••')

    vi.advanceTimersByTime(9000)
    await flushPromises()
    expect(firstValue()).not.toBe('R$ ••••')

    vi.advanceTimersByTime(1500)
    await flushPromises()
    expect(firstValue()).toBe('R$ ••••')

    // revelar de novo reinicia a contagem
    await wrapper.find('.eye-toggle').trigger('click')
    await flushPromises()
    expect(firstValue()).not.toBe('R$ ••••')
    vi.advanceTimersByTime(10000)
    await flushPromises()
    expect(firstValue()).toBe('R$ ••••')
  })

  it('mostra divisor de troca de caixa entre sessões no histórico', async () => {
    apiMock.get.mockResolvedValue({
      today: '2026-08-21',
      caixa: { open: true, opened_at: '2026-08-21 08:00:00' },
      caixa_sessions: [
        {
          id: 1,
          opened_at: '2026-08-19 08:00:00',
          closed_at: '2026-08-20 18:00:00',
          status: 'closed',
        },
        { id: 2, opened_at: '2026-08-21 08:00:00', closed_at: null, status: 'open' },
      ],
      periods: {
        hoje: { total: 50, count: 1, days: 1, avg: 50 },
        '7d': { total: 80, count: 2, days: 2, avg: 40 },
        mes: { total: 80, count: 2, days: 2, avg: 40 },
        mes_anterior: { total: 0, count: 0, days: 0, avg: 0 },
      },
      sales: [
        {
          kind: 'pdv',
          id: 10,
          date: '2026-08-21',
          total: 50,
          obs: null,
          time: '14:30',
          items: [],
          payment: 'Dinheiro',
          cancelled: false,
          in_caixa: true,
          caixa_id: 2,
        },
        {
          kind: 'pdv',
          id: 9,
          date: '2026-08-20',
          total: 30,
          obs: null,
          time: '10:00',
          items: [],
          payment: 'PIX',
          cancelled: false,
          in_caixa: false,
          caixa_id: 1,
        },
      ],
    })

    const wrapper = mountView()
    await flushPromises()

    const dividers = wrapper.findAll('.caixa-divider')
    expect(dividers.length).toBe(1)
    expect(dividers[0].text()).toContain('Caixa fechado')
    expect(dividers[0].text()).toContain('novo caixa aberto')
  })

  it('mostra badge fiscal e abre o modal com XML/DANFE', async () => {
    apiMock.get.mockImplementation(
      withFiscal(10, {
        id: 4,
        status: 'autorizada',
        has_xml: true,
        has_danfe: true,
        error_message: '',
      })
    )
    const wrapper = mountView()
    await flushPromises()

    const badge = wrapper.findAll('.sale-row')[0].find('.fiscal-badge')
    expect(badge.text()).toContain('Autorizada')

    await badge.trigger('click')
    await flushPromises()

    expect(wrapper.find('.fiscal-modal-body').exists()).toBe(true)
    const footer = wrapper.find('.fiscal-modal-footer').text()
    expect(footer).toContain('XML')
    expect(footer).toContain('DANFE')
    expect(footer).toContain('Cancelar nota')
  })

  it.each(['autorizada', 'pendente_autorizacao'])(
    'não abre a edição de venda com nota %s',
    async (status) => {
      withFiscal(10, { id: 4, status })
      const wrapper = mountView()
      await flushPromises()
      apiMock.get.mockClear()

      await wrapper.findAll('.sale-row')[0].findAll('.sale-actions .icon-btn')[1].trigger('click')
      await flushPromises()

      expect(wrapper.find('.sale-edit-modal').exists()).toBe(false)
      expect(apiMock.get).not.toHaveBeenCalledWith('/sales/orders/10')
    }
  )

  it('emite a nota de uma venda sem nota pelo modal fiscal', async () => {
    apiMock.post.mockResolvedValue({
      ok: true,
      status: 'autorizada',
      message: '',
      document: {
        id: 9,
        order_id: 10,
        status: 'autorizada',
        has_xml: true,
        has_danfe: true,
        error_message: '',
      },
    })
    const wrapper = mountView()
    await flushPromises()

    await wrapper.findAll('.sale-row')[0].find('.fiscal-badge').trigger('click')
    await flushPromises()
    await wrapper.find('.fiscal-modal-footer .btn-primary').trigger('click')
    await flushPromises()

    expect(apiMock.post).toHaveBeenCalledWith('/fiscal/emitir', { order_id: 10 })
    expect(wrapper.find('.fiscal-badge').text()).toContain('Autorizada')
  })

  it('cancela a nota fiscal com justificativa', async () => {
    apiMock.get.mockImplementation(
      withFiscal(10, {
        id: 4,
        status: 'autorizada',
        has_xml: true,
        has_danfe: true,
        error_message: '',
      })
    )
    apiMock.post.mockResolvedValue({ ok: true })
    const wrapper = mountView()
    await flushPromises()

    await wrapper.findAll('.sale-row')[0].find('.fiscal-badge').trigger('click')
    await flushPromises()
    await wrapper.find('.fiscal-modal-footer .btn-danger').trigger('click')
    await flushPromises()

    await wrapper.find('.confirm-input input').setValue('erro na emissao da nota')
    await wrapper.findAll('.modal-footer .btn-danger').at(-1).trigger('click')
    await flushPromises()

    expect(apiMock.post).toHaveBeenCalledWith('/fiscal/4/cancelar', {
      justificativa: 'erro na emissao da nota',
    })
  })

  it('mostra o banner de notas pendentes e reenvia em lote', async () => {
    apiMock.get.mockImplementation((url) => {
      if (String(url) === '/fiscal/pendentes') {
        return Promise.resolve({
          count: 1,
          documents: [
            {
              id: 3,
              order_id: 10,
              status: 'pendente',
              error_message: 'SEFAZ fora do ar',
              order: { id: 10, total: 50 },
            },
          ],
        })
      }
      return Promise.resolve(salesResponse(url))
    })
    apiMock.post.mockResolvedValue({ authorized: 1, pending: 0 })

    const wrapper = mountView()
    await flushPromises()

    expect(wrapper.find('.fiscal-banner').text()).toContain('1 nota fiscal com problema')
    expect(wrapper.find('.fiscal-banner').text()).toContain('Venda #10')
    expect(wrapper.find('.fiscal-banner').text()).toContain('SEFAZ fora do ar')

    await wrapper.find('.fiscal-banner-action').trigger('click')
    await flushPromises()

    expect(apiMock.post).toHaveBeenCalledWith('/fiscal/reenviar-pendentes', { limit: 50 })
  })
})

import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const apiMock = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }))
vi.mock('@/api/client', () => ({ api: apiMock }))
vi.mock('element-plus', () => ({ ElMessage: { warning: vi.fn(), error: vi.fn() } }))

import SaleEditModal from '@/views/SaleEditModal.vue'

const box = { id: 1, product_id: 7, name: 'Cerveja', quantity: 1, unit_price: 45, factor: 12 }
const unit = { id: 2, product_id: 7, name: 'Cerveja', quantity: 2, unit_price: 5, factor: 1 }

async function open(order) {
  apiMock.get.mockImplementation((path) =>
    Promise.resolve(
      path === '/pdv'
        ? {
            products: [{ id: 7, name: 'Cerveja', price: 5, stock: 50, barcode: '' }],
            methods: [
              { id: 1, name: 'Dinheiro' },
              { id: 2, name: 'PIX' },
            ],
          }
        : { order: { id: 10, obs: '', method_id: 1, discount: 0, delivery_fee: 0, ...order } }
    )
  )
  apiMock.put.mockResolvedValue({})
  const wrapper = mount(SaleEditModal, { props: { orderId: 10 } })
  await flushPromises()
  return wrapper
}

const save = async (wrapper) => {
  await wrapper.find('.btn-primary').trigger('click')
  await flushPromises()
}
const text = (wrapper, selector) => wrapper.find(selector).text().replace(/\u00a0/g, ' ')

describe('SaleEditModal', () => {
  beforeEach(() => vi.clearAllMocks())

  it('envia o id de cada linha do mesmo produto', async () => {
    const wrapper = await open({ items: [box, unit], payments: [{ method_id: 1, amount: 55 }] })
    await save(wrapper)
    const [, payload] = apiMock.put.mock.calls[0]
    expect(payload.items).toEqual([
      { id: 1, product_id: 7, quantity: 1 },
      { id: 2, product_id: 7, quantity: 2 },
    ])
    expect(payload.payments).toBeUndefined()
  })

  it('adicionar o produto avulso não soma na linha da caixa', async () => {
    const wrapper = await open({ items: [box], payments: [{ method_id: 1, amount: 45 }] })
    await wrapper.find('.sale-edit-search input').setValue('cerveja')
    await wrapper.find('.pdv-suggestion').trigger('mousedown')
    expect(text(wrapper, '.sale-edit-total strong')).toBe('R$ 50,00')
    await save(wrapper)
    expect(apiMock.put.mock.calls[0][1].items[1]).toEqual({ id: null, product_id: 7, quantity: 1 })
  })

  it('total considera desconto e taxa de entrega', async () => {
    const wrapper = await open({ items: [box], discount: 5, delivery_fee: 8, payments: [] })
    expect(text(wrapper, '.sale-edit-total strong')).toBe('R$ 48,00')
  })

  const split = [
    { method_id: 1, amount: 15 },
    { method_id: 2, amount: 30 },
  ]

  it('mantém o pagamento dividido e barra valor insuficiente', async () => {
    const wrapper = await open({ items: [box], payments: split })
    const input = wrapper.findAll('.sale-edit-split input')[0]
    await input.setValue('10,00')
    await save(wrapper)
    expect(apiMock.put).not.toHaveBeenCalled()

    await input.setValue('15,00')
    await save(wrapper)
    expect(apiMock.put.mock.calls[0][1].payments).toEqual([
      { method_id: 1, amount: '15.00' },
      { method_id: 2, amount: '30.00' },
    ])
  })

  it('escolher uma forma única desfaz a divisão', async () => {
    const wrapper = await open({ items: [box], payments: split })
    await wrapper.findAll('.pdv-method')[0].trigger('click')
    await save(wrapper)
    expect(apiMock.put.mock.calls[0][1].payments).toEqual([{ method_id: 1, amount: '45.00' }])
  })
})

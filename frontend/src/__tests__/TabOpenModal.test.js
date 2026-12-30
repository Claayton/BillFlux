import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount } from '@vue/test-utils'

import TabOpenModal from '@/components/TabOpenModal.vue'

let wrapper = null

function mountModal(props = {}) {
  wrapper = mount(TabOpenModal, {
    props: { total: 15, itemCount: 3, ...props },
  })
  return wrapper
}

describe('TabOpenModal', () => {
  afterEach(() => {
    if (wrapper) {
      wrapper.unmount()
      wrapper = null
    }
  })

  it('mostra o total e começa com "Imprimir comanda" marcado', () => {
    mountModal()
    expect(wrapper.find('.modal.is-open').exists()).toBe(true)
    expect(wrapper.text()).toMatch(/R\$\s*15,00/)
    expect(wrapper.find('.tab-open-ticket input').element.checked).toBe(true)
  })

  it('confirma desabilitado só sem identificação', async () => {
    mountModal()
    const confirm = wrapper.find('.modal-footer .btn-primary')
    expect(confirm.element.disabled).toBe(true)

    await wrapper.find('#tab_identification').setValue('Mesa 2')
    expect(confirm.element.disabled).toBe(false)
  })

  it('sem itens no balcão abre vazia e sem imprimir', async () => {
    mountModal({ total: 0, itemCount: 0 })
    expect(wrapper.text()).toContain('abre vazia')
    await wrapper.find('#tab_identification').setValue('Mesa 5')
    await wrapper.find('.modal-footer .btn-primary').trigger('click')
    expect(wrapper.emitted('confirm')[0][0]).toEqual({
      identification: 'Mesa 5',
      print: false,
      moveItems: false,
    })
  })

  it('tira o foco da busca e põe na identificação', () => {
    const search = document.createElement('input')
    document.body.appendChild(search)
    search.focus()
    wrapper = mount(TabOpenModal, {
      props: { total: 0, itemCount: 0 },
      attachTo: document.body,
    })
    expect(document.activeElement.id).toBe('tab_identification')
    search.remove()
  })

  it('pode deixar os itens no balcão', async () => {
    mountModal()
    await wrapper.find('.tab-open-move input').setValue(false)
    await wrapper.find('#tab_identification').setValue('Mesa 5')
    await wrapper.find('.modal-footer .btn-primary').trigger('click')
    expect(wrapper.emitted('confirm')[0][0]).toMatchObject({ print: false, moveItems: false })
  })

  it('Enter confirma com identificação aparada e print true', async () => {
    mountModal()
    await wrapper.find('#tab_identification').setValue('  Mesa 2  ')
    await wrapper.find('#tab_identification').trigger('keydown', { key: 'Enter' })

    expect(wrapper.emitted('confirm')).toHaveLength(1)
    expect(wrapper.emitted('confirm')[0][0]).toEqual({
      identification: 'Mesa 2',
      print: true,
      moveItems: true,
    })
  })

  it('desmarcar a impressão envia print false', async () => {
    mountModal()
    await wrapper.find('#tab_identification').setValue('João')
    await wrapper.find('.tab-open-ticket input').setValue(false)
    await wrapper.find('.modal-footer .btn-primary').trigger('click')

    expect(wrapper.emitted('confirm')[0][0]).toEqual({
      identification: 'João',
      print: false,
      moveItems: true,
    })
  })

  it('Esc e Cancelar emitem cancel', async () => {
    mountModal()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(wrapper.emitted('cancel')).toHaveLength(1)

    await wrapper.find('.modal-cancel').trigger('click')
    expect(wrapper.emitted('cancel')).toHaveLength(2)
  })

  it('botão mostra "Abrindo…" e bloqueia duplo envio durante loading', async () => {
    mountModal({ loading: true })
    await wrapper.find('#tab_identification').setValue('Mesa 3')

    const confirm = wrapper.find('.modal-footer .btn-primary')
    expect(confirm.element.disabled).toBe(true)
    expect(confirm.text()).toContain('Abrindo…')
    await confirm.trigger('click')
    expect(wrapper.emitted('confirm')).toBeUndefined()
  })
})

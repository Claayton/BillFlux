<script setup>
import { ref, computed, nextTick, onMounted, onBeforeUnmount } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '@/api/client'
import { maskMoney, moneyToDecimal } from '@/utils/format'
import { normalizeForSearch } from '@/utils/normalize'
import { paymentIcon, paymentColor } from '@/utils/payment'
import { readPdvCache, writePdvCache, getPdvStamp } from '@/utils/pdvCache'
import { TAB_STATUS, tabLabel } from '@/utils/tabs'
import SaleReceiptModal from '@/views/SaleReceiptModal.vue'
import TabOpenModal from '@/components/TabOpenModal.vue'
import TabListModal from '@/components/TabListModal.vue'
import TabPrintModal from '@/components/TabPrintModal.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import logoUrl from '@/assets/logo.png'

const products = ref([])
const methods = ref([])
const customers = ref([])
const selectedCustomer = ref(null)
const customerSearch = ref('')
const showCustomerDropdown = ref(false)
const search = ref('')
const suggestions = ref([])
const highlighted = ref(-1)
const finishing = ref(false)
const receiptOrder = ref(null)
const caixaOpen = ref(null)

const checkoutOpen = ref(false)
const payAmounts = ref({})
const payInputs = ref([])
const paySelectedIndex = ref(0)

const discountOpen = ref(false)
const discountType = ref('percent')
const discountInput = ref('')
const discount = ref(null)

// Entrega: dados opcionais + taxa que entra no total da venda (fora da NFC-e).
const deliveryOpen = ref(false)
const deliveryForm = ref({ name: '', phone: '', address: '', fee: '' })
const delivery = ref(null)
const deliveryFee = computed(() => {
  const fee = Number(delivery.value?.fee || 0)
  return Number.isFinite(fee) && fee > 0 ? fee : 0
})

const searchInput = ref(null)
const cart = ref(new Map())

// ---------- Comandas (tabs) ----------
const TAB_STORAGE_KEY = 'pdv.active_tab'
const activeTab = ref(null) // detalhe da comanda em atendimento no PDV
const tabOpenModal = ref(false)
const tabListOpen = ref(false)
const tabsList = ref([])
const tabsLoading = ref(false)
const tabPrint = ref(null) // detalhe da comanda na tela de impressão
const tabConfirm = ref(null) // comanda aguardando confirmação de cancelamento
const tabBusy = ref(false) // abrindo/selecionando/fechando/cancelando
const tabSyncing = ref(false) // sincronização de itens em andamento
const tabSyncError = ref(false) // última sincronização falhou (itens não salvos)
let minimizeOnPrint = false // imprimir a comanda ativa minimiza depois

const cartItems = computed(() => Array.from(cart.value.values()))
const cartCount = computed(() => cartItems.value.reduce((sum, item) => sum + item.qty, 0))
const cartTotal = computed(() => Math.round(cartItems.value.reduce((sum, item) => sum + item.price * item.qty, 0) * 100) / 100)
const countLabel = computed(() => cartCount.value + (cartCount.value === 1 ? ' item' : ' itens'))
const cartTotalAfter = computed(() =>
  Math.round(
    Math.max(0, cartTotal.value - (discount.value || 0) + deliveryFee.value) * 100
  ) / 100
)

// Prévia enquanto o operador digita a taxa no modal de entrega.
const deliveryFormFee = computed(() => moneyToDecimal(deliveryForm.value.fee) || 0)
const deliveryFormTotal = computed(
  () =>
    Math.round(
      Math.max(0, cartTotal.value - (discount.value || 0) + deliveryFormFee.value) * 100
    ) / 100
)

// Pagamentos preenchidos no fechamento (valor > 0).
const paymentsEntered = computed(() =>
  methods.value
    .map((m) => ({ method_id: m.id, amount: moneyToDecimal(payAmounts.value[m.id]) || 0 }))
    .filter((p) => p.amount > 0)
)
const paymentsTotal = computed(() =>
  Math.round(paymentsEntered.value.reduce((sum, p) => sum + p.amount, 0) * 100) / 100
)
const paymentDiff = computed(
  () => Math.round((paymentsTotal.value - cartTotalAfter.value) * 100) / 100
)
const canConfirm = computed(() => paymentsTotal.value >= cartTotalAfter.value && cartTotalAfter.value >= 0)

// Valor que "carrega" junto com o foco: pré-preenche o primeiro método e,
// enquanto não for digitado por cima, a seta move esse valor entre formas.
const defaultPayAmount = computed(() => maskMoney(String(Math.round(cartTotalAfter.value * 100))))

const discountPreview = computed(() => {
  if (cartTotal.value <= 0) return 0
  const raw = parseFloat(
    (discountInput.value || '').replace(/[^\d.,]/g, '').replace(',', '.')
  )
  if (Number.isNaN(raw) || raw <= 0) return 0
  const value =
    discountType.value === 'percent' ? (cartTotal.value * raw) / 100 : raw
  return Math.min(Math.max(0, value), cartTotal.value)
})

function formatBRL(value) {
  return (
    'R$ ' +
    value
      .toFixed(2)
      .replace('.', ',')
      .replace(/\B(?=(\d{3})+(?!\d))/g, '.')
  )
}

async function load() {
  try {
    // Cache local del catálogo: si el stamp no cambió, no re-descargamos
    // productos/presentaciones/clientes (solo precios/stock se invalidan al
    // cambiar el stamp tras movimientos/ediciones).
    let stamp = null
    try {
      stamp = (await api.get('/pdv/stamp')).stamp
    } catch {
      stamp = getPdvStamp()
    }
    const cached = stamp ? readPdvCache(stamp) : null
    if (cached) {
      products.value = cached.products
      methods.value = cached.methods
      customers.value = cached.customers || []
    } else {
      const pdvData = await api.get('/pdv')
      products.value = pdvData.products
      methods.value = pdvData.methods
      customers.value = pdvData.customers || []
      if (stamp) {
        writePdvCache(stamp, {
          products: pdvData.products,
          methods: pdvData.methods,
          customers: pdvData.customers || [],
        })
      }
    }
    // El estado del caixa siempre se consulta en vivo (es barato).
    const caixaData = await api.get('/caixa').catch(() => ({ open: null }))
    caixaOpen.value = !!caixaData.open
    searchInput.value?.focus()
  } catch (error) {
    ElMessage.error(error.message)
  }
}

function byId(productId) {
  return products.value.find((p) => p.id === productId)
}

function findUnit(product, unitId) {
  if (!product || !product.units) return null
  return product.units.find((u) => u.id === unitId) || null
}

function defaultUnit(product) {
  if (!product) return { id: 0, name: 'Unidade', factor: 1, price: 0, is_default: true }
  const units = product.units || []
  // Prefere a apresentação de fator 1 (padrão primeiro) — nunca o pack como base.
  const base =
    units.find((u) => (u.factor || 1) === 1 && u.is_default) ||
    units.find((u) => (u.factor || 1) === 1)
  if (base) return base
  return { id: 0, name: 'Unidade', factor: 1, price: product.price || 0, is_default: true }
}

function cartKey(productId, unitId) {
  return productId + '_' + (unitId || 0)
}

// Estoque pode ficar negativo: sem bloqueio por estoque.
function addToCart(product, unit) {
  if (!product || !unit) return
  const key = cartKey(product.id, unit.id)
  const existing = cart.value.get(key)
  if (existing) {
    existing.qty += 1
  } else {
    cart.value.set(key, {
      id: product.id,
      key,
      name: product.name,
      unitName: unit.name,
      price: unit.price || product.price,
      stock: product.stock,
      qty: 1,
      factor: unit.factor,
      unitId: unit.id,
      hasMultipleUnits: (product.units || []).length > 1,
    })
  }
  scheduleTabSync()
}

function setQty(key, quantity) {
  const item = cart.value.get(key)
  if (!item) return
  item.qty = Math.max(1, quantity)
  scheduleTabSync()
}

function changeQty(key, delta) {
  const item = cart.value.get(key)
  if (!item) return
  const next = item.qty + delta
  if (next < 1) return
  item.qty = next
  scheduleTabSync()
}

function removeItem(key) {
  cart.value.delete(key)
  if (cart.value.size === 0) {
    discount.value = null
    delivery.value = null
  }
  scheduleTabSync()
}

// ---------- Comandas (tabs) ----------
// O PDV tem uma aba "Venda balcão" e uma por comanda. Cada aba guarda o seu
// cliente, desconto e entrega; o carrinho do balcão espera enquanto o operador
// atende uma comanda (os itens das comandas ficam no servidor).
//
// Enquanto uma comanda está aberta no PDV, o carrinho É a comanda: cada
// mutação é sincronizada com o backend (PUT /tabs/<id>/items), de forma
// serializada/coalescida — não depende só do estado local do navegador.

const COUNTER_STORAGE_KEY = 'pdv.counter'
const parkedCounter = ref(null) // venda balcão em espera (null = está na tela)
const tabDrafts = new Map() // id da comanda -> { customer, discount, delivery }

const sortedTabs = computed(() => [...tabsList.value].sort((a, b) => a.number - b.number))
const counterSummary = computed(() => {
  const items = parkedCounter.value ? parkedCounter.value.items : activeTab.value ? [] : cartItems.value
  const count = items.reduce((sum, item) => sum + item.qty, 0)
  if (!count) return 'Livre'
  const total = items.reduce((sum, item) => sum + item.price * item.qty, 0)
  return `${count} ${count === 1 ? 'item' : 'itens'} · ${formatBRL(total)}`
})

function currentDraft() {
  return {
    customer: selectedCustomer.value,
    discount: discount.value,
    delivery: delivery.value,
  }
}

function applyDraft(draft) {
  selectedCustomer.value = draft?.customer || null
  customerSearch.value = draft?.customer?.name || ''
  showCustomerDropdown.value = false
  discount.value = draft?.discount || null
  delivery.value = draft?.delivery || null
}

/** Guarda a aba atual antes de trocar. */
function parkCurrent() {
  if (activeTab.value) {
    tabDrafts.set(activeTab.value.id, currentDraft())
    return
  }
  parkedCounter.value = { items: cartItems.value, ...currentDraft() }
  // sobrevive a recarregar a página durante o atendimento da comanda
  sessionStorage.setItem(COUNTER_STORAGE_KEY, JSON.stringify(parkedCounter.value))
}

/** Volta para a venda balcão, com o carrinho que ficou esperando. */
function showCounter() {
  const parked = parkedCounter.value
  activeTab.value = null
  tabSyncError.value = false
  cart.value = new Map((parked?.items || []).map((item) => [item.key, item]))
  applyDraft(parked)
  parkedCounter.value = null
  sessionStorage.removeItem(TAB_STORAGE_KEY)
  sessionStorage.removeItem(COUNTER_STORAGE_KEY)
  nextTick(() => searchInput.value?.focus())
}

function readParkedCounter() {
  try {
    const parked = JSON.parse(sessionStorage.getItem(COUNTER_STORAGE_KEY) || 'null')
    return parked && Array.isArray(parked.items) ? parked : null
  } catch {
    return null
  }
}

function buildTabItemsPayload() {
  return cartItems.value.map((item) => ({
    product_id: item.id,
    quantity: item.qty,
    unit_id: item.unitId || null,
  }))
}

let tabSyncInFlight = false
let tabSyncDirty = false
let tabSyncPromise = Promise.resolve()

function scheduleTabSync() {
  if (!activeTab.value) return
  if (tabSyncInFlight) {
    tabSyncDirty = true
    return
  }
  tabSyncInFlight = true
  tabSyncing.value = true
  tabSyncPromise = runTabSync()
}

async function runTabSync() {
  try {
    do {
      tabSyncDirty = false
      const tabId = activeTab.value?.id
      if (!tabId) return
      const data = await api.put(`/tabs/${tabId}/items`, {
        items: buildTabItemsPayload(),
      })
      if (activeTab.value && activeTab.value.id === tabId) {
        activeTab.value = { ...activeTab.value, ...data.tab }
        const listed = tabsList.value.find((t) => t.id === tabId)
        if (listed) listed.total = data.tab.total
      }
      tabSyncError.value = false
    } while (tabSyncDirty)
  } catch (error) {
    tabSyncError.value = true
    ElMessage.error(error.message)
  } finally {
    tabSyncInFlight = false
    tabSyncing.value = false
  }
}

/**
 * Espera a comanda atual terminar de salvar, tentando de novo se falhou.
 * Devolve false quando ainda há itens não salvos: não troque de aba.
 */
async function flushTabSync() {
  if (!activeTab.value) return true
  if (tabSyncError.value && !tabSyncInFlight) scheduleTabSync()
  while (tabSyncInFlight) await tabSyncPromise
  if (!tabSyncError.value) return true
  // Fechada/cancelada em outro terminal: não há mais o que salvar.
  try {
    const data = await api.get(`/tabs/${activeTab.value.id}`)
    if (data.tab.status !== TAB_STATUS.OPEN) {
      ElMessage.warning(
        `Comanda ${tabLabel(data.tab.number)} já foi encerrada em outro terminal.`
      )
      refreshTabs()
      return true
    }
  } catch {
    /* sem conexão: os itens continuam na tela */
  }
  return false
}

/** Carrega os itens da comanda no carrinho e assume o contexto no PDV. */
function enterTab(tab) {
  const items = new Map()
  for (const item of tab.items || []) {
    const product = byId(item.product_id)
    const unit = product
      ? (product.units || []).find((u) => u.id === item.unit_id)
      : null
    const unitId = item.unit_id || 0
    items.set(cartKey(item.product_id, unitId), {
      id: item.product_id,
      key: cartKey(item.product_id, unitId),
      name: item.name,
      unitName: unit ? unit.name : 'Unidade',
      price: item.unit_price,
      stock: product ? product.stock : 0,
      qty: item.quantity,
      factor: item.factor || 1,
      unitId,
      hasMultipleUnits: product ? (product.units || []).length > 1 : false,
    })
  }
  cart.value = items
  applyDraft(tabDrafts.get(tab.id))
  tabSyncError.value = false
  activeTab.value = tab
  sessionStorage.setItem(TAB_STORAGE_KEY, String(tab.id))
  tabListOpen.value = false
  nextTick(() => {
    searchInput.value?.focus()
    const el = document.querySelector('.pdv-context.is-active')
    if (el && typeof el.scrollIntoView === 'function') {
      el.scrollIntoView({ block: 'nearest', inline: 'nearest' })
    }
  })
}

async function refreshTabs() {
  try {
    const data = await api.get('/tabs?status=open')
    tabsList.value = data.tabs || []
  } catch {
    /* lista de apoio: falha não bloqueia o PDV */
  }
}

function openTabModal() {
  if (tabBusy.value) return
  tabOpenModal.value = true
}

async function confirmOpenTab({ identification, print, moveItems }) {
  tabBusy.value = true
  try {
    if (!(await flushTabSync())) return
    // só o carrinho do balcão pode virar comanda
    const moving = moveItems && !activeTab.value
    const data = await api.post('/tabs', {
      identification,
      items: moving ? buildTabItemsPayload() : [],
    })
    if (moving) {
      // cliente, desconto e entrega acompanham os itens
      tabDrafts.set(data.tab.id, currentDraft())
      cart.value = new Map()
      applyDraft(null)
    }
    parkCurrent()
    // entra no contexto: o carrinho passa a espelhar a comanda no servidor
    // (obrigatório: PUT /items substitui a lista inteira)
    enterTab(data.tab)
    tabOpenModal.value = false
    ElMessage.success(`Comanda ${tabLabel(data.tab.number)} aberta com sucesso.`)
    refreshTabs()
    if (print) tabPrint.value = data.tab
  } catch (error) {
    ElMessage.error(error.message)
  } finally {
    tabBusy.value = false
  }
}

async function openTabList() {
  tabListOpen.value = true
  tabsLoading.value = true
  try {
    await refreshTabs()
  } finally {
    tabsLoading.value = false
  }
}

async function selectTab(tab) {
  if (tabBusy.value || finishing.value) return
  if (activeTab.value && activeTab.value.id === tab.id) {
    tabListOpen.value = false
    return
  }
  tabBusy.value = true
  try {
    const data = await api.get(`/tabs/${tab.id}`)
    if (data.tab.status !== TAB_STATUS.OPEN) {
      ElMessage.warning(`Comanda ${tabLabel(tab.number)} não está mais aberta.`)
      refreshTabs()
      return
    }
    // por último: pega também o que foi lançado enquanto a outra carregava
    if (!(await flushTabSync())) return
    parkCurrent()
    enterTab(data.tab)
    refreshTabs()
  } catch (error) {
    ElMessage.error(error.message)
  } finally {
    tabBusy.value = false
  }
}

/** Volta ao balcão sem fechar a comanda: ela já está salva no servidor. */
async function leaveTab() {
  if (!activeTab.value || tabBusy.value || finishing.value) return
  tabBusy.value = true
  try {
    if (!(await flushTabSync())) return
    parkCurrent()
    showCounter()
  } finally {
    tabBusy.value = false
  }
}

async function reprintActiveTab() {
  if (!activeTab.value) return
  if (!(await flushTabSync())) return
  // ao imprimir a comanda ativa, volta ao balcão depois de imprimir (não fecha)
  minimizeOnPrint = true
  tabPrint.value = activeTab.value
}

async function printTabFromList(tab) {
  try {
    const data = await api.get(`/tabs/${tab.id}`)
    tabListOpen.value = false
    tabPrint.value = data.tab
  } catch (error) {
    ElMessage.error(error.message)
  }
}

function closeTabPrint() {
  minimizeOnPrint = false
  tabPrint.value = null
}

function onTabPrinted(tabData) {
  if (activeTab.value && activeTab.value.id === tabData.id) {
    activeTab.value = { ...activeTab.value, print_count: tabData.print_count }
  }
  const listed = tabsList.value.find((t) => t.id === tabData.id)
  if (listed) listed.print_count = tabData.print_count
  // Impressão da comanda ativa: fecha o modal e minimiza (comanda segue aberta).
  if (minimizeOnPrint && activeTab.value && activeTab.value.id === tabData.id) {
    minimizeOnPrint = false
    tabPrint.value = null
    leaveTab()
  }
}

function requestCancelTab(tab) {
  tabConfirm.value = tab
}

async function confirmCancelTab() {
  const tab = tabConfirm.value
  if (!tab) return
  tabBusy.value = true
  try {
    await api.post(`/tabs/${tab.id}/cancel`, {})
    ElMessage.success(`Comanda ${tabLabel(tab.number)} cancelada.`)
    tabConfirm.value = null
    tabListOpen.value = false
    tabDrafts.delete(tab.id)
    if (activeTab.value && activeTab.value.id === tab.id) showCounter()
    refreshTabs()
  } catch (error) {
    ElMessage.error(error.message)
  } finally {
    tabBusy.value = false
  }
}

/** Restaura a comanda em atendimento (e o balcão) após recarregar a página. */
async function restoreActiveTab() {
  parkedCounter.value = readParkedCounter()
  await restoreTabFromStorage()
  if (!activeTab.value && parkedCounter.value) showCounter()
}

async function restoreTabFromStorage() {
  const raw = sessionStorage.getItem(TAB_STORAGE_KEY)
  if (!raw) return
  const tabId = Number(raw)
  if (!tabId) {
    sessionStorage.removeItem(TAB_STORAGE_KEY)
    return
  }
  try {
    const data = await api.get(`/tabs/${tabId}`)
    if (data.tab.status === TAB_STATUS.OPEN) {
      enterTab(data.tab)
      refreshTabs()
      ElMessage.info(`Comanda ${tabLabel(data.tab.number)} restaurada.`)
    } else {
      sessionStorage.removeItem(TAB_STORAGE_KEY)
    }
  } catch {
    sessionStorage.removeItem(TAB_STORAGE_KEY)
  }
}

// ---------- Busca / sugestões ----------
function buildSuggestions(term) {
  const lower = normalizeForSearch(term)
  const results = []
  for (const p of products.value) {
    if (normalizeForSearch(p.name).includes(lower) || normalizeForSearch(p.barcode || '').includes(lower)) {
      const units = p.units || []
      // Unidade-base (fator 1) sempre: das apresentações ou sintetizada do preço.
      const base = defaultUnit(p)
      results.push({ ...p, _unit: base, _suggestionKey: p.id + '_base' })
      // Caixas/packs (fator > 1) aparecem como opções próprias.
      for (const u of units) {
        if ((u.factor || 1) > 1) {
          results.push({ ...p, _unit: u, _suggestionKey: p.id + '_' + u.id })
        }
      }
    }
  }
  return results
}

function matchBarcode(raw) {
  const term = raw.trim().toLowerCase()
  for (const p of products.value) {
    if (p.barcode && p.barcode.toLowerCase() === term) {
      return { product: p, unit: defaultUnit(p) }
    }
    if (p.units) {
      for (const u of p.units) {
        if (u.barcode && u.barcode.toLowerCase() === term) {
          return { product: p, unit: u }
        }
      }
    }
  }
  return null
}

function matchName(raw) {
  const term = normalizeForSearch(raw)
  for (const p of products.value) {
    if (normalizeForSearch(p.name) === term) {
      return { product: p, unit: defaultUnit(p) }
    }
  }
  return null
}

// Adiciona um produto ao carrinho (estoque pode ficar negativo, sem bloqueio).
function tryAdd(product, unit) {
  if (!product) return false
  addToCart(product, unit || defaultUnit(product))
  return true
}

function showSuggestions() {
  suggestions.value = buildSuggestions(search.value.trim())
  highlighted.value = -1
}

function setHighlight(index) {
  highlighted.value = index
  nextTick(() => {
    const el = document.querySelector('#pdv-suggestions .pdv-suggestion.is-highlighted')
    if (el && typeof el.scrollIntoView === 'function') {
      el.scrollIntoView({ block: 'nearest' })
    }
  })
}

function clearSearch() {
  search.value = ''
  suggestions.value = []
  highlighted.value = -1
  searchInput.value?.focus()
}

function addFromSuggestion(item) {
  if (tryAdd(item, item._unit)) clearSearch()
}

let audioCtx = null

/** Bipe de erro via Web Audio (o bip do leitor é hardware e não é
 *  controlável por software; o navegador emite este som quando o
 *  código não existe no sistema). */
async function playErrorBeep() {
  try {
    const AC = window.AudioContext || window.webkitAudioContext
    if (!AC) return
    audioCtx = audioCtx || new AC()
    if (audioCtx.state === 'suspended') {
      await audioCtx.resume()
    }
    const t = audioCtx.currentTime
    for (const offset of [0, 0.22]) {
      const osc = audioCtx.createOscillator()
      const gain = audioCtx.createGain()
      osc.type = 'square'
      osc.frequency.value = 180
      gain.gain.setValueAtTime(0.0001, t + offset)
      gain.gain.exponentialRampToValueAtTime(0.25, t + offset + 0.02)
      gain.gain.exponentialRampToValueAtTime(0.0001, t + offset + 0.18)
      osc.connect(gain)
      gain.connect(audioCtx.destination)
      osc.start(t + offset)
      osc.stop(t + offset + 0.2)
    }
  } catch {
    /* ambiente sem áudio: só a mensagem visual */
  }
}

function closeAudio() {
  try {
    const ctx = audioCtx
    audioCtx = null
    if (ctx && typeof ctx.close === 'function') ctx.close().catch(() => {})
  } catch {
    /* ignora */
  }
}

function handleEnter() {
  const raw = search.value.trim()
  if (!raw) return

  const multiply = raw.match(/^(\d+)\s*\*\s*(.+)$/)
  if (multiply) {
    const n = parseInt(multiply[1], 10)
    const match = matchBarcode(multiply[2].trim()) || matchName(multiply[2].trim())
    if (match) {
      for (let i = 0; i < n; i++) {
        addToCart(match.product, match.unit)
      }
      clearSearch()
      return
    }
    playErrorBeep()
    ElMessage.warning('Produto não encontrado.')
    return
  }

  const match = matchBarcode(raw)
  if (match) {
    addToCart(match.product, match.unit)
    clearSearch()
    return
  }

  if (highlighted.value >= 0 && suggestions.value[highlighted.value]) {
    const item = suggestions.value[highlighted.value]
    if (tryAdd(item, item._unit)) clearSearch()
    return
  }

  const exactMatch = matchName(raw)
  if (exactMatch) {
    addToCart(exactMatch.product, exactMatch.unit)
    clearSearch()
    return
  }

  if (suggestions.value.length === 1) {
    const item = suggestions.value[0]
    if (tryAdd(item, item._unit)) clearSearch()
    return
  }

  playErrorBeep()
  ElMessage.warning('Produto não encontrado.')
}

function onSearchInput() {
  showSuggestions()
}

function onSearchKeydown(event) {
  if (event.key === 'Enter') {
    event.preventDefault()
    handleEnter()
  } else if (event.key === 'ArrowDown') {
    event.preventDefault()
    if (suggestions.value.length) {
      setHighlight(
        highlighted.value < 0 ? 0 : (highlighted.value + 1) % suggestions.value.length
      )
    }
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    if (suggestions.value.length) {
      setHighlight(
        highlighted.value < 0
          ? suggestions.value.length - 1
          : (highlighted.value - 1 + suggestions.value.length) % suggestions.value.length
      )
    }
  } else if (event.key === 'Escape' && (suggestions.value.length || search.value)) {
    event.preventDefault() // só limpa a busca; não sai da comanda
    search.value = ''
    suggestions.value = []
  }
}

function hideSuggestions() {
  setTimeout(() => {
    suggestions.value = []
  }, 150)
}

// ---------- Cliente ----------
const filteredCustomers = computed(() => {
  const q = normalizeForSearch(customerSearch.value)
  if (!q) return customers.value
  return customers.value.filter((c) =>
    normalizeForSearch(c.name).includes(q) ||
    normalizeForSearch(c.cpf_cnpj || '').includes(q)
  )
})

function selectCustomer(customer) {
  selectedCustomer.value = customer
  customerSearch.value = customer.name
  showCustomerDropdown.value = false
}

function clearCustomer() {
  selectedCustomer.value = null
  customerSearch.value = ''
}

function onCustomerInput(event) {
  customerSearch.value = event.target.value
  showCustomerDropdown.value = true
  if (!event.target.value) {
    selectedCustomer.value = null
  }
}

// ---------- Desconto (F3) ----------
function openDiscount() {
  if (cart.value.size === 0) return
  discountInput.value = discount.value ? String(discount.value) : ''
  discountType.value = discount.value ? 'value' : 'percent'
  discountOpen.value = true
}

function applyDiscount() {
  discount.value = Math.round(discountPreview.value * 100) / 100 || null
  discountOpen.value = false
}

function clearDiscount() {
  discount.value = null
  discountInput.value = ''
  discountOpen.value = false
}

// ---------- Entrega (F9) ----------
function openDelivery() {
  if (cart.value.size === 0) return
  deliveryForm.value = {
    name: delivery.value?.name || '',
    phone: delivery.value?.phone || '',
    address: delivery.value?.address || '',
    fee: delivery.value?.fee
      ? maskMoney(String(Math.round(delivery.value.fee * 100)))
      : '',
  }
  deliveryOpen.value = true
}

function onDeliveryFeeInput(event) {
  deliveryForm.value.fee = maskMoney(event.target.value)
}

function applyDelivery() {
  const fee = moneyToDecimal(deliveryForm.value.fee) || 0
  if (fee < 0) {
    ElMessage.warning('Taxa de entrega inválida.')
    return
  }
  const data = {
    name: (deliveryForm.value.name || '').trim(),
    phone: (deliveryForm.value.phone || '').trim(),
    address: (deliveryForm.value.address || '').trim(),
    fee: Math.round(fee * 100) / 100,
  }
  if (!data.name && !data.phone && !data.address && data.fee <= 0) {
    delivery.value = null
  } else {
    delivery.value = data
  }
  deliveryOpen.value = false
  nextTick(() => searchInput.value?.focus())
}

function clearDelivery() {
  delivery.value = null
  deliveryForm.value = { name: '', phone: '', address: '', fee: '' }
  deliveryOpen.value = false
}

// ---------- Finalizar venda (F2) ----------
function finishSale() {
  if (!caixaOpen.value) {
    ElMessage.warning('Nenhum caixa aberto. Abra o caixa antes de registrar vendas.')
    return
  }
  if (cart.value.size === 0) return
  const amounts = {}
  methods.value.forEach((m) => {
    amounts[m.id] = ''
  })
  if (cartTotalAfter.value > 0 && methods.value.length) {
    // Dinheiro (primeira forma) já vem com o total, selecionado
    amounts[methods.value[0].id] = defaultPayAmount.value
  }
  payAmounts.value = amounts
  payInputs.value = []
  paySelectedIndex.value = 0
  checkoutOpen.value = true
  nextTick(() => focusPayInput(0))
}

function focusPayInput(index) {
  paySelectedIndex.value = index
  const el = payInputs.value[index]
  if (!el) return
  el.focus()
  // se o campo ainda guarda o total padrão, deixa selecionado pra digitar
  // por cima (ex: nota de 10,00 na compra de 5,00)
  if (payAmounts.value[methods.value[index]?.id] === defaultPayAmount.value) {
    el.select()
  }
}

// Clique na linha de uma forma (uso com mouse): seleciona a forma e o valor.
// - Se só existe o total pré-preenchido, move o total pra forma clicada.
// - Se o operador já digitou valores (split), completa o restante na clicada.
function selectMethod(index) {
  const method = methods.value[index]
  if (!method) return
  const total = cartTotalAfter.value
  if (total > 0) {
    const entered = paymentsEntered.value
    const pristine = entered.length === 1 && entered[0].amount === total
    if (pristine) {
      const amounts = {}
      methods.value.forEach((m) => {
        amounts[m.id] = ''
      })
      amounts[method.id] = defaultPayAmount.value
      payAmounts.value = amounts
    } else if (!payAmounts.value[method.id]) {
      const others = entered
        .filter((p) => p.method_id !== method.id)
        .reduce((sum, p) => sum + p.amount, 0)
      const remaining = Math.max(0, Math.round((total - others) * 100) / 100)
      payAmounts.value[method.id] =
        remaining > 0 ? maskMoney(String(Math.round(remaining * 100))) : ''
    }
  }
  paySelectedIndex.value = index
  nextTick(() => focusPayInput(index))
}

function onPayInput(event, methodId) {
  payAmounts.value[methodId] = maskMoney(event.target.value)
}

// Setas navegam entre as formas; a seleção mostra o campo já preenchido com o
// restante (ou move o total pré-preenchido), igual ao clique.
function onPayKeydown(event, index) {
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    if (index + 1 < methods.value.length) selectMethod(index + 1)
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    if (index > 0) selectMethod(index - 1)
  } else if (event.key === 'Enter') {
    event.preventDefault()
    confirmCheckout()
  }
}

function usesFiadoPayment() {
  const aliases = ['fiado', 'crediario']
  return paymentsEntered.value.some((payment) => {
    const method = methods.value.find((m) => m.id === payment.method_id)
    return method && aliases.includes(normalizeForSearch(method.name))
  })
}

async function confirmCheckout() {
  if (finishing.value) return
  if (!methods.value.length) {
    ElMessage.warning('Nenhuma forma de pagamento ativa.')
    return
  }
  const payload = {
    discount: discount.value || 0,
  }
  if (!activeTab.value) {
    // venda normal: envia o carrinho; comanda fecha com os itens gravados
    payload.items = cartItems.value.map((item) => ({
      product_id: item.id,
      quantity: item.qty,
      unit_id: item.unitId || null,
    }))
  }
  if (selectedCustomer.value) {
    payload.customer_id = selectedCustomer.value.id
  }
  if (delivery.value) {
    payload.delivery = {
      name: delivery.value.name || null,
      phone: delivery.value.phone || null,
      address: delivery.value.address || null,
      fee: Number(delivery.value.fee || 0).toFixed(2),
    }
  }
  if (cartTotalAfter.value <= 0) {
    // venda de valor zero: fecha na primeira forma sem valores
    payload.method_id = methods.value[0].id
  } else {
    if (!paymentsEntered.value.length) {
      ElMessage.warning('Informe o valor recebido.')
      focusPayInput(0)
      return
    }
    if (!canConfirm.value) {
      ElMessage.warning('Falta ' + formatBRL(Math.abs(paymentDiff.value)) + ' para fechar o valor.')
      return
    }
    if (usesFiadoPayment() && !selectedCustomer.value) {
      ElMessage.warning('Venda fiada: selecione o cliente para gerar o débito.')
      return
    }
    payload.payments = paymentsEntered.value.map((p) => ({
      method_id: p.method_id,
      amount: p.amount.toFixed(2),
    }))
  }
  finishing.value = true
  let orderId = null
  try {
    let data
    if (activeTab.value) {
      // garante itens atualizados antes do fechamento
      if (!(await flushTabSync())) return
      const tabId = activeTab.value.id
      const label = tabLabel(activeTab.value.number)
      data = await api.post(`/tabs/${tabId}/close`, payload)
      tabDrafts.delete(tabId)
      showCounter()
      ElMessage.success(`Comanda ${label} finalizada com sucesso.`)
    } else {
      data = await api.post('/pdv/complete', payload)
      cart.value = new Map()
      applyDraft(null) // próximo cliente começa do zero
    }
    orderId = data.order.order_id
    checkoutOpen.value = false
    receiptOrder.value = { id: orderId, kind: 'pdv' }
    refreshTabs()
  } catch (error) {
    ElMessage.error(error.message)
    return
  } finally {
    finishing.value = false
  }
}

function closeReceipt() {
  receiptOrder.value = null
  searchInput.value?.focus()
}

function onGlobalKeydown(event) {
  // modal aberto: cada modal cuida do próprio teclado (F2/Esc)
  if (
    receiptOrder.value ||
    tabPrint.value ||
    tabOpenModal.value ||
    tabListOpen.value ||
    tabConfirm.value
  ) {
    return
  }
  if (deliveryOpen.value) {
    if (event.key === 'Escape') {
      event.preventDefault()
      deliveryOpen.value = false
    } else if (event.key === 'Enter') {
      event.preventDefault()
      applyDelivery()
    }
    return
  }
  if (discountOpen.value) {
    if (event.key === 'Escape') {
      event.preventDefault()
      discountOpen.value = false
    }
    return
  }
  if (event.key === 'F2') {
    event.preventDefault()
    if (checkoutOpen.value) {
      confirmCheckout()
    } else {
      finishSale()
    }
  } else if (event.key === 'F3' && !checkoutOpen.value) {
    event.preventDefault()
    openDiscount()
  } else if (event.key === 'F4' && !checkoutOpen.value) {
    event.preventDefault()
    if (tabOpenModal.value) return
    openTabModal()
  } else if (event.key === 'F9' && !checkoutOpen.value) {
    event.preventDefault()
    openDelivery()
  } else if (event.key === 'Escape') {
    if (checkoutOpen.value) {
      checkoutOpen.value = false
    } else if (activeTab.value && !event.defaultPrevented) {
      leaveTab()
    }
  }
}

let tabsTimer = null
let unmounted = false

onMounted(async () => {
  document.addEventListener('keydown', onGlobalKeydown)
  await load()
  refreshTabs()
  await restoreActiveTab()
  // comandas abertas em outros terminais aparecem nas abas
  if (!unmounted) tabsTimer = setInterval(() => !document.hidden && refreshTabs(), 30000)
})

onBeforeUnmount(() => {
  unmounted = true
  clearInterval(tabsTimer)
  document.removeEventListener('keydown', onGlobalKeydown)
  closeAudio()
})
</script>

<template>
  <div class="pdv-screen" :class="{ 'is-tab': activeTab }">
    <header class="pdv-topbar">
      <router-link class="pdv-brand" to="/pdv" aria-label="Ponto de venda">
        <img class="pdv-brand-mark" :src="logoUrl" alt="BeeFlux" />
        <span class="pdv-brand-text">eeFlux</span>
      </router-link>

      <span class="pdv-topbar-spacer"></span>

      <router-link class="pdv-exit" to="/sales" title="Sair do PDV" aria-label="Sair do PDV">
        <i class="fas fa-arrow-left"></i>
      </router-link>
    </header>

    <div v-if="caixaOpen === false" class="pdv-caixa-warning">
      <i class="fas fa-exclamation-triangle"></i>
      <span>Caixa fechado — abra o caixa para iniciar as vendas.</span>
      <router-link to="/caixa" class="btn btn-sm btn-warning">Abrir caixa</router-link>
    </div>

    <nav class="pdv-contexts" aria-label="Vendas em andamento">
      <div class="pdv-contexts-list">
        <button
          type="button"
          class="pdv-context is-counter"
          :class="{ 'is-active': !activeTab }"
          :aria-pressed="!activeTab"
          @click="leaveTab"
        >
          <span class="pdv-context-name"><i class="fas fa-shopping-cart"></i> Venda balcão</span>
          <span class="pdv-context-sub">{{ counterSummary }}</span>
        </button>
        <button
          v-for="tab in sortedTabs"
          :key="tab.id"
          type="button"
          class="pdv-context"
          :class="{ 'is-active': activeTab?.id === tab.id }"
          :aria-pressed="activeTab?.id === tab.id"
          :title="`Comanda ${tabLabel(tab.number)} · ${tab.identification}`"
          @click="selectTab(tab)"
        >
          <span class="pdv-context-name">{{ tab.identification }}</span>
          <span class="pdv-context-sub">
            {{ formatBRL(activeTab?.id === tab.id ? cartTotal : tab.total || 0) }}
          </span>
        </button>
      </div>
      <button type="button" class="pdv-open-tab" :disabled="tabBusy" @click="openTabModal">
        <i class="fas fa-plus"></i> Nova comanda <kbd>F4</kbd>
      </button>
      <button v-if="tabsList.length" type="button" class="pdv-tabs-btn" @click="openTabList">
        Ver todas <span class="pdv-tabs-count">{{ tabsList.length }}</span>
      </button>
    </nav>

    <div v-if="activeTab" class="pdv-tabbar">
      <span class="pdv-tabbar-icon"><i class="fas fa-clipboard-list"></i></span>
      <span class="pdv-tabbar-info">
        <small>Atendendo comanda {{ tabLabel(activeTab.number) }}</small>
        <strong>{{ activeTab.identification }}</strong>
      </span>
      <span v-if="tabSyncing" class="pdv-tabbar-sync">
        <i class="fas fa-circle-notch fa-spin"></i> Salvando…
      </span>
      <button
        v-else-if="tabSyncError"
        type="button"
        class="pdv-tabbar-sync is-error"
        @click="flushTabSync"
      >
        <i class="fas fa-exclamation-triangle"></i> Não salva · Tentar de novo
      </button>
      <span v-else class="pdv-tabbar-sync is-saved"><i class="fas fa-check"></i> Salva</span>
      <span class="pdv-tabbar-actions">
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          title="Imprime e volta ao balcão"
          @click="reprintActiveTab"
        >
          <i class="fas fa-print"></i> Imprimir conta
        </button>
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          title="A comanda continua aberta e salva"
          @click="leaveTab"
        >
          <i class="fas fa-arrow-left"></i> Voltar ao balcão <kbd>Esc</kbd>
        </button>
      </span>
    </div>

    <main class="pdv-main">
      <section class="pdv-items" id="pdv-items">
        <div class="pdv-search-wrap">
          <i class="fas fa-search pdv-search-icon"></i>
          <input
            ref="searchInput"
            id="pdv-search"
            v-model="search"
            class="pdv-search"
            type="text"
            placeholder="Digite o código de barras ou o nome do produto..."
            autocomplete="off"
            spellcheck="false"
            @input="onSearchInput"
            @keydown="onSearchKeydown"
            @blur="hideSuggestions"
          />
          <div id="pdv-suggestions" class="pdv-suggestions" :hidden="!suggestions.length">
            <button
              v-for="(item, i) in suggestions"
              :key="item._suggestionKey"
              type="button"
              class="pdv-suggestion"
              :class="{ 'is-highlighted': i === highlighted }"
              @mousedown.prevent="addFromSuggestion(item)"
            >
              <span class="pdv-suggestion-info">
                <span class="pdv-suggestion-name">{{ item.name }} <small v-if="(item.units || []).length > 1" class="pdv-unit-tag">{{ item._unit.name }}</small></span>
                <span class="pdv-suggestion-sub">{{ item.barcode ? 'Cód.: ' + item.barcode : (item._unit?.barcode ? 'Cód.: ' + item._unit.barcode : 'Sem código de barras') }}</span>
              </span>
              <span class="pdv-suggestion-price">{{ formatBRL(item._unit?.price || item.price) }}</span>
              <span class="pdv-suggestion-stock" :class="{ 'is-out': item.stock <= 0 }">
                {{ item.stock <= 0 ? 'Esgotado' : item.stock + ' un' }}
              </span>
            </button>
          </div>
        </div>

        <!-- Banner da comanda em atendimento -->

        <div class="pdv-items-head">
          <span>{{ activeTab ? 'Itens da comanda' : 'Itens do carrinho' }}</span>
          <span class="pdv-items-count" id="cart-count">{{ countLabel }}</span>
        </div>

        <div class="pdv-list" id="cart-items">
          <div v-if="!cartItems.length" class="pdv-empty">
            <div class="pdv-empty-icon"><i class="fas fa-shopping-cart"></i></div>
            <h2>{{ activeTab ? 'Comanda sem itens' : 'Carrinho vazio' }}</h2>
            <p>Digite o código de barras ou o nome do produto para começar.</p>
          </div>

          <div v-for="item in cartItems" :key="item.key" class="pdv-row">
            <span class="pdv-row-num">#{{ item.id }}</span>
            <span class="pdv-row-qty">{{ item.qty }}</span>
            <span class="pdv-row-info">
              <span class="pdv-row-name">{{ item.name }} <small v-if="item.hasMultipleUnits" class="pdv-unit-tag">{{ item.unitName }}</small></span>
              <span class="pdv-row-sub">{{ formatBRL(item.price) }} / {{ item.unitName === 'Unidade' ? 'un' : item.unitName.toLowerCase() }}</span>
            </span>
            <span class="pdv-row-price">{{ formatBRL(item.price * item.qty) }}</span>
            <span class="pdv-row-qty-ctrl">
              <button
                type="button"
                :aria-label="'Diminuir quantidade de ' + item.name"
                :disabled="item.qty <= 1"
                @click="changeQty(item.key, -1)"
              >
                &minus;
              </button>
              <button
                type="button"
                :aria-label="'Aumentar quantidade de ' + item.name"
                @click="changeQty(item.key, 1)"
              >
                +
              </button>
            </span>
            <span class="pdv-row-remove">
              <button type="button" class="pdv-row-remove-btn" :aria-label="'Remover ' + item.name" @click="removeItem(item.key)">
                <i class="fas fa-times"></i>
              </button>
            </span>
          </div>
        </div>

        <div class="pdv-customer-row">
          <div class="pdv-customer-search">
            <i class="fas fa-user"></i>
            <input
              :value="customerSearch"
              type="text"
              placeholder="Buscar cliente (nome ou CPF/CNPJ)…"
              @input="onCustomerInput"
              @focus="showCustomerDropdown = true"
              @click.outside="showCustomerDropdown = false"
            />
            <button
              v-if="selectedCustomer"
              type="button"
              class="pdv-customer-clear"
              @click="clearCustomer"
              title="Limpar cliente"
            >
              <i class="fas fa-times"></i>
            </button>
          </div>
          <div v-if="showCustomerDropdown && filteredCustomers.length" class="pdv-customer-dropdown">
            <div
              v-for="c in filteredCustomers"
              :key="c.id"
              class="pdv-customer-option"
              @click="selectCustomer(c)"
            >
              <span class="pdv-customer-name">{{ c.name }}</span>
              <span v-if="c.cpf_cnpj" class="pdv-customer-doc">{{ c.cpf_cnpj }}</span>
            </div>
          </div>
          <span v-if="selectedCustomer" class="pdv-customer-badge">
            <i class="fas fa-user-check"></i> {{ selectedCustomer.name }}
          </span>
        </div>

        <div class="pdv-footer-inline">
          <div class="pdv-footer-left">
            <button
              type="button"
              class="btn btn-ghost btn-sm pdv-discount-btn"
              :disabled="cartCount === 0"
              @click="openDiscount"
            >
              <i class="fas fa-tags"></i> Desconto <kbd>F3</kbd>
            </button>
            <button
              type="button"
              class="btn btn-ghost btn-sm pdv-delivery-btn"
              :class="{ 'is-active': delivery }"
              :disabled="cartCount === 0"
              @click="openDelivery"
            >
              <i class="fas fa-motorcycle"></i> Entrega <kbd>F9</kbd>
            </button>
            <div class="pdv-footer-totals">
              <span class="pdv-footer-count" id="footer-count">{{ countLabel }}</span>
              <span class="pdv-footer-subtotal">Subtotal {{ formatBRL(cartTotal) }}</span>
              <span v-if="discount" class="pdv-footer-discount">
                Desconto &minus;{{ formatBRL(discount) }}
              </span>
              <span v-if="deliveryFee" class="pdv-footer-delivery">
                Entrega +{{ formatBRL(deliveryFee) }}
              </span>
              <span class="pdv-footer-total" id="cart-total">{{ formatBRL(cartTotalAfter) }}</span>
            </div>
          </div>
          <div class="pdv-footer-right">
            <button
              type="button"
              id="pdv-finish"
              class="btn btn-primary pdv-finish"
              :disabled="cartCount === 0 || finishing || tabBusy"
              @click="finishSale"
            >
              <i class="fas fa-check-circle"></i>
              {{ finishing ? (activeTab ? 'Finalizando…' : 'Concluindo…') : (activeTab ? 'Receber ' + formatBRL(cartTotalAfter) : 'Concluir venda') }}
              <kbd>F2</kbd>
            </button>
          </div>
        </div>
      </section>

      <aside class="pdv-panel">
        <div v-if="cartItems.length" class="pdv-panel-block pdv-summary">
          <h3>Resumo</h3>
          <div class="pdv-summary-rows">
            <div class="pdv-summary-row">
              <span>Itens</span>
              <strong>{{ cartCount }}</strong>
            </div>
            <div class="pdv-summary-row">
              <span>Subtotal</span>
              <strong>{{ formatBRL(cartTotal) }}</strong>
            </div>
            <div v-if="discount" class="pdv-summary-row">
              <span>Desconto</span>
              <strong>&minus;{{ formatBRL(discount) }}</strong>
            </div>
            <div v-if="selectedCustomer" class="pdv-summary-row is-customer">
              <span>Cliente</span>
              <strong>{{ selectedCustomer.name }}</strong>
            </div>
            <div v-if="delivery" class="pdv-summary-row is-delivery">
              <span>Entrega</span>
              <strong>{{ delivery.name || delivery.phone || 'Com entrega' }}</strong>
            </div>
            <div v-if="delivery?.address" class="pdv-summary-row is-delivery-address">
              <span>Endereço</span>
              <strong>{{ delivery.address }}</strong>
            </div>
            <div v-if="deliveryFee" class="pdv-summary-row">
              <span>Taxa de entrega</span>
              <strong>{{ formatBRL(deliveryFee) }}</strong>
            </div>
          </div>
          <div class="pdv-summary-total">
            <span>Total</span>
            <strong>{{ formatBRL(cartTotalAfter) }}</strong>
          </div>
        </div>
        <div class="pdv-panel-block pdv-panel-shortcuts">
          <h3>Atalhos</h3>
          <ul class="pdv-shortcuts">
            <li><kbd>F2</kbd> <span>{{ activeTab ? 'Receber a comanda' : 'Concluir venda' }}</span></li>
            <li><kbd>F3</kbd> <span>Desconto</span></li>
            <li><kbd>F4</kbd> <span>Nova comanda</span></li>
            <li v-if="activeTab"><kbd>Esc</kbd> <span>Voltar ao balcão</span></li>
            <li><kbd>F9</kbd> <span>Entrega</span></li>
            <li><kbd>N*</kbd> <span>Multiplicar (ex: 3*7890001)</span></li>
            <li><kbd>+ / −</kbd> <span>Alterar quantidade</span></li>
          </ul>
        </div>
      </aside>
    </main>

    <!-- Desconto -->
    <div class="modal" :class="{ 'is-open': discountOpen }">
      <div class="modal-content modal-content-sm">
        <div class="modal-header">
          <h2>Desconto</h2>
          <button type="button" class="modal-close" aria-label="Fechar" @click="discountOpen = false">&times;</button>
        </div>
        <div class="pdv-modal-body">
          <div class="pdv-discount-type" role="group" aria-label="Tipo de desconto">
            <button
              type="button"
              :class="{ 'is-active': discountType === 'percent' }"
              @click="discountType = 'percent'"
            >
              %
            </button>
            <button
              type="button"
              :class="{ 'is-active': discountType === 'value' }"
              @click="discountType = 'value'"
            >
              R$
            </button>
          </div>
          <div class="form-field">
            <label :for="'discount_input'">Desconto {{ discountType === 'percent' ? '(%)' : '(R$)' }}</label>
            <input
              id="discount_input"
              v-model="discountInput"
              type="text"
              :placeholder="discountType === 'percent' ? 'Ex: 10' : 'Ex: 5,00'"
              inputmode="decimal"
              autofocus
            />
          </div>
          <div class="pdv-discount-summary">
            <div class="pdv-discount-line">
              <span>Subtotal</span>
              <strong>{{ formatBRL(cartTotal) }}</strong>
            </div>
            <div class="pdv-discount-line" v-if="discountPreview">
              <span>Desconto</span>
              <strong class="is-negative">&minus;{{ formatBRL(discountPreview) }}</strong>
            </div>
            <div class="pdv-discount-line is-total">
              <span>Total</span>
              <strong>{{ formatBRL(cartTotal - discountPreview) }}</strong>
            </div>
          </div>
        </div>
        <div class="modal-footer">
          <button v-if="discount" type="button" class="btn btn-ghost" @click="clearDiscount">
            <i class="fas fa-times"></i> Remover
          </button>
          <button type="button" class="btn btn-ghost modal-cancel" @click="discountOpen = false">Cancelar</button>
          <button type="button" class="btn btn-primary" :disabled="discountPreview <= 0" @click="applyDiscount">
            <i class="fas fa-check"></i> Aplicar
          </button>
        </div>
      </div>
    </div>

    <!-- Entrega -->
    <div class="modal" :class="{ 'is-open': deliveryOpen }">
      <div class="modal-content modal-content-sm pdv-delivery-modal">
        <div class="modal-header">
          <h2>Entrega</h2>
          <button type="button" class="modal-close" aria-label="Fechar" @click="deliveryOpen = false">&times;</button>
        </div>
        <div class="pdv-modal-body">
          <p class="pdv-delivery-hint">
            Campos opcionais. A taxa entra no total da venda e <strong>não</strong> na NFC-e.
          </p>
          <div class="form-field">
            <label for="delivery_name">Nome</label>
            <input id="delivery_name" v-model="deliveryForm.name" type="text" placeholder="Quem vai receber" autocomplete="off" />
          </div>
          <div class="form-field">
            <label for="delivery_phone">Telefone</label>
            <input id="delivery_phone" v-model="deliveryForm.phone" type="text" placeholder="(00) 00000-0000" autocomplete="off" />
          </div>
          <div class="form-field">
            <label for="delivery_address">Endereço</label>
            <input id="delivery_address" v-model="deliveryForm.address" type="text" placeholder="Rua, número, bairro..." autocomplete="off" />
          </div>
          <div class="form-field">
            <label for="delivery_fee">Taxa de entrega (R$)</label>
            <input
              id="delivery_fee"
              :value="deliveryForm.fee"
              type="text"
              inputmode="numeric"
              placeholder="0,00"
              autocomplete="off"
              @input="onDeliveryFeeInput"
            />
          </div>
          <div v-if="deliveryFormFee" class="pdv-delivery-preview">
            Total com entrega: <strong>{{ formatBRL(deliveryFormTotal) }}</strong>
          </div>
        </div>
        <div class="modal-footer">
          <button v-if="delivery" type="button" class="btn btn-ghost" @click="clearDelivery">
            <i class="fas fa-times"></i> Remover
          </button>
          <button type="button" class="btn btn-ghost modal-cancel" @click="deliveryOpen = false">Cancelar</button>
          <button type="button" class="btn btn-primary" @click="applyDelivery">
            <i class="fas fa-check"></i> Aplicar
          </button>
        </div>
      </div>
    </div>

    <!-- Finalizar venda -->
    <div class="modal" :class="{ 'is-open': checkoutOpen }">
      <div class="modal-content pdv-checkout-modal">
        <div class="modal-header">
          <h2>{{ activeTab ? 'Finalizar comanda · ' + activeTab.identification : 'Finalizar venda' }}</h2>
          <button type="button" class="modal-close" aria-label="Fechar" @click="checkoutOpen = false">&times;</button>
        </div>
        <div class="pdv-modal-body">
          <div class="pdv-checkout-total">
            <span>Total</span>
            <strong>{{ formatBRL(cartTotalAfter) }}</strong>
            <small v-if="deliveryFee" class="pdv-checkout-delivery">
              Inclui {{ formatBRL(deliveryFee) }} de entrega
            </small>
          </div>

          <div class="pdv-paylist" v-if="methods.length">
            <div
              v-for="(m, i) in methods"
              :key="m.id"
              class="pdv-payrow"
              :class="{ 'is-selected': paySelectedIndex === i }"
              @click="selectMethod(i)"
            >
              <span class="pdv-payicon" :class="paymentColor(m.name)">
                <i :class="paymentIcon(m.name)"></i>
              </span>
              <span class="pdv-payname">{{ m.name }}</span>
              <div v-if="paySelectedIndex === i" class="pdv-payfield" @click.stop>
                <span>R$</span>
                <input
                  :ref="(el) => (payInputs[i] = el)"
                  :value="payAmounts[m.id]"
                  type="text"
                  inputmode="numeric"
                  :aria-label="'Valor em ' + m.name"
                  placeholder="0,00"
                  autocomplete="off"
                  @focus="paySelectedIndex = i"
                  @input="onPayInput($event, m.id)"
                  @keydown="onPayKeydown($event, i)"
                />
              </div>
              <span v-else-if="payAmounts[m.id]" class="pdv-payamount">{{ payAmounts[m.id] }}</span>
              <span v-else class="pdv-payempty">Selecionar</span>
            </div>
            <div class="pdv-paystatus">
              <template v-if="paymentsEntered.length">
                <div v-if="paymentDiff > 0" class="pay-troco">
                  <span class="pay-troco-label"><i class="fas fa-coins"></i> Troco</span>
                  <strong>{{ formatBRL(paymentDiff) }}</strong>
                </div>
                <div v-else-if="paymentDiff < 0" class="pay-missing">
                  <i class="fas fa-exclamation-circle"></i>
                  <span>Falta</span>
                  <strong>{{ formatBRL(Math.abs(paymentDiff)) }}</strong>
                </div>
                <div v-else class="pay-ok">
                  <i class="fas fa-check-circle"></i> Valor fechado
                </div>
              </template>
            </div>
            <p class="pdv-payhint">
              <i class="fas fa-mouse-pointer"></i> Clique numa forma pra pagar; setas ↑/↓ navegam entre elas.
            </p>
          </div>
          <p v-if="!methods.length" class="pdv-panel-note">
            Nenhuma forma ativa. Configure em
            <router-link to="/payments">Formas de pagamento</router-link>.
          </p>
        </div>
        <div class="modal-footer pdv-checkout-footer">
          <button type="button" class="btn btn-ghost modal-cancel" @click="checkoutOpen = false">Cancelar <kbd>Esc</kbd></button>
          <button
            type="button"
            class="btn btn-primary"
            :disabled="finishing || !canConfirm"
            @click="confirmCheckout"
          >
            <i class="fas fa-check-circle"></i> {{ finishing ? 'Finalizando…' : (activeTab ? 'Finalizar comanda' : 'Finalizar venda') }}
            <kbd>F2</kbd>
          </button>
        </div>
      </div>
    </div>

    <!-- Cupom e ações pós-venda (emitir/imprimir/nova venda) -->
    <SaleReceiptModal
      v-if="receiptOrder"
      :sale="receiptOrder"
      mode="post-sale"
      @close="closeReceipt"
    />

    <!-- Comandas: abrir / listar / imprimir / cancelar -->
    <TabOpenModal
      v-if="tabOpenModal"
      :total="cartTotalAfter"
      :item-count="activeTab ? 0 : cartCount"
      :loading="tabBusy"
      @confirm="confirmOpenTab"
      @cancel="tabOpenModal = false"
    />

    <TabListModal
      v-if="tabListOpen"
      :tabs="tabsList"
      :loading="tabsLoading"
      :active-id="activeTab ? activeTab.id : null"
      @close="tabListOpen = false"
      @select="selectTab"
      @print="printTabFromList"
      @cancel="requestCancelTab"
    />

    <TabPrintModal
      v-if="tabPrint"
      :tab="tabPrint"
      @close="closeTabPrint"
      @printed="onTabPrinted"
    />

    <ConfirmDialog
      v-if="tabConfirm"
      title="Cancelar comanda"
      :message="`Cancelar a comanda ${tabLabel(tabConfirm.number)} (${tabConfirm.identification})? O estoque dos itens será devolvido.`"
      confirm-label="Cancelar comanda"
      danger
      @confirm="confirmCancelTab"
      @cancel="tabConfirm = null"
    />
  </div>
</template>

<style scoped>
.pdv-caixa-warning {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 16px;
  background: color-mix(in srgb, #f59e0b 12%, white);
  border-bottom: 1px solid color-mix(in srgb, #f59e0b 30%, transparent);
  color: #92400e;
  font-size: 14px;
  font-weight: 600;
  flex-shrink: 0;
}
.pdv-caixa-warning i {
  font-size: 16px;
}
.pdv-caixa-warning .btn-warning {
  margin-left: auto;
  padding: 5px 14px;
  font-size: 13px;
  background: #f59e0b;
  color: #fff;
  border: none;
  border-radius: 6px;
  text-decoration: none;
  white-space: nowrap;
}
.pdv-caixa-warning .btn-warning:hover {
  background: #d97706;
}
.pdv-screen {
  height: 100vh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: #ffffff;
  color: #111827;
}
.pdv-row-remove-btn {
  border: none;
  background: transparent;
  color: var(--text-muted);
  font-size: 15px;
  cursor: pointer;
  padding: 6px 10px;
  border-radius: var(--radius-sm);
}
.pdv-row-remove-btn:hover {
  color: var(--danger);
  background: var(--surface-hover);
}
.modal-footer {
  margin-top: 0;
  padding: 16px 24px 20px;
}
.pdv-checkout-footer {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: 10px;
}

.pdv-checkout-footer .btn-primary {
  background: var(--brand-gradient);
  border: none;
  border-radius: var(--brand-radius-sm);
  box-shadow: var(--brand-shadow-btn);
}

.pdv-checkout-footer .btn-primary:hover:not(:disabled) {
  background: var(--brand-gradient-hover);
  box-shadow: var(--brand-shadow-btn-hover);
}

.pdv-checkout-footer .btn-primary:disabled {
  filter: saturate(0.6);
  box-shadow: none;
}
.pdv-checkout-total {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  padding: 4px 0 16px;
}
.pdv-checkout-total span {
  font-size: 13px;
  color: var(--text-muted, #9ca3af);
  text-transform: uppercase;
  letter-spacing: 0.06em;
}
.pdv-checkout-total strong {
  font-size: 40px;
  line-height: 1.1;
  font-weight: 800;
  letter-spacing: -0.5px;
  color: #111827;
  font-variant-numeric: tabular-nums;
}
.pdv-paylist {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.pdv-payrow {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 8px 12px;
  border: 1px solid var(--border, #e5e7eb);
  border-radius: var(--brand-radius-sm);
  background: var(--surface, #ffffff);
  cursor: pointer;
  transition: border-color 0.15s ease, box-shadow 0.15s ease, background 0.15s ease;
}
.pdv-payrow:hover {
  border-color: color-mix(in srgb, var(--primary) 45%, var(--border, #e5e7eb));
}
.pdv-payrow.is-selected {
  border-color: var(--primary);
  box-shadow: var(--brand-input-ring);
}
.pdv-payicon {
  width: 32px;
  height: 32px;
  border-radius: var(--radius-sm, 8px);
  display: grid;
  place-items: center;
  font-size: 14px;
  background: color-mix(in srgb, currentColor 12%, transparent);
  flex-shrink: 0;
}
.pdv-payname {
  flex: 1;
  font-weight: 600;
  font-size: 14px;
}
.pdv-payamount {
  font-weight: 700;
  font-size: 14px;
  font-variant-numeric: tabular-nums;
  color: var(--text, #111827);
}
.pdv-payempty {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-muted, #9ca3af);
}
.pdv-payfield {
  display: flex;
  align-items: center;
  gap: 6px;
  border: 1px solid var(--border, #e5e7eb);
  border-radius: var(--brand-radius-sm);
  padding: 0 12px;
  height: 40px;
  background: #ffffff;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
.pdv-payfield span {
  color: var(--text-muted, #9ca3af);
  font-size: 13px;
}
.pdv-payfield input {
  border: none;
  outline: none;
  width: 96px;
  text-align: right;
  font-size: 14px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  background: transparent;
}
.pdv-payfield:focus-within {
  border-color: var(--primary);
  box-shadow: var(--brand-input-ring);
}
.pdv-payfield input:focus {
  box-shadow: none;
  outline: none;
}
.pdv-paystatus {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 10px;
  min-height: 66px;
}
.pdv-paystatus .pay-troco,
.pdv-paystatus .pay-missing,
.pdv-paystatus .pay-ok {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 54px;
  box-sizing: border-box;
  padding: 12px 16px;
  border-radius: 12px;
  font-weight: 700;
  animation: paystatus-in 0.18s ease-out;
}
.pdv-paystatus .pay-troco {
  justify-content: space-between;
  background: color-mix(in srgb, var(--success, #16a34a) 12%, white);
  border: 1px solid color-mix(in srgb, var(--success, #16a34a) 35%, transparent);
}
.pdv-paystatus .pay-troco-label {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  font-weight: 800;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--success, #16a34a);
}
.pdv-paystatus .pay-troco-label i {
  font-size: 16px;
}
.pdv-paystatus .pay-troco strong {
  font-size: 30px;
  line-height: 1;
  font-weight: 800;
  letter-spacing: -0.5px;
  color: var(--success, #16a34a);
  font-variant-numeric: tabular-nums;
}
.pdv-paystatus .pay-missing {
  background: color-mix(in srgb, var(--danger, #dc2626) 10%, white);
  border: 1px solid color-mix(in srgb, var(--danger, #dc2626) 30%, transparent);
  color: var(--danger, #dc2626);
}
.pdv-paystatus .pay-missing i {
  font-size: 16px;
}
.pdv-paystatus .pay-missing strong {
  margin-left: auto;
  font-size: 18px;
  font-weight: 800;
  font-variant-numeric: tabular-nums;
}
.pdv-paystatus .pay-ok {
  justify-content: center;
  background: color-mix(in srgb, var(--success, #16a34a) 10%, white);
  border: 1px solid color-mix(in srgb, var(--success, #16a34a) 30%, transparent);
  color: var(--success, #16a34a);
  font-size: 14px;
}
.pdv-paystatus .pay-ok i {
  font-size: 16px;
}
@keyframes paystatus-in {
  from {
    opacity: 0;
    transform: translateY(-4px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}
.pdv-payhint {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  font-size: 12px;
  color: var(--text-secondary, #6b7280);
}

/* Customer selector */
.pdv-customer-row {
  position: relative;
  padding: 8px 16px;
}
.pdv-customer-search {
  display: flex;
  align-items: center;
  gap: 8px;
  background: var(--surface, #fff);
  border: 1px solid var(--border, #d1d5db);
  border-radius: 8px;
  padding: 6px 10px;
}
.pdv-customer-search i {
  color: var(--text-muted, #999);
  font-size: 13px;
}
.pdv-customer-search input {
  flex: 1;
  border: none;
  outline: none;
  font-size: 13px;
  background: transparent;
}
.pdv-customer-clear {
  background: none;
  border: none;
  color: var(--text-muted, #999);
  cursor: pointer;
  padding: 2px;
}
.pdv-customer-clear:hover {
  color: var(--danger, #dc2626);
}
.pdv-customer-dropdown {
  position: absolute;
  left: 16px;
  right: 16px;
  background: var(--surface, #fff);
  border: 1px solid var(--border, #d1d5db);
  border-radius: 8px;
  box-shadow: 0 4px 12px rgba(0,0,0,0.12);
  max-height: 160px;
  overflow-y: auto;
  z-index: 20;
}
.pdv-customer-option {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  cursor: pointer;
  font-size: 13px;
}
.pdv-customer-option:hover {
  background: var(--surface-hover, #f3f4f6);
}
.pdv-customer-name {
  font-weight: 600;
}
.pdv-customer-doc {
  color: var(--text-muted, #999);
  font-size: 12px;
}
.pdv-customer-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-top: 6px;
  font-size: 12px;
  font-weight: 600;
  color: var(--primary, #2563eb);
  background: color-mix(in srgb, var(--primary, #2563eb) 10%, transparent);
  padding: 3px 8px;
  border-radius: 4px;
}
.pdv-unit-tag {
  display: inline-block;
  font-size: 11px;
  font-weight: 700;
  color: var(--primary, #4f46e5);
  background: color-mix(in srgb, var(--primary, #4f46e5) 10%, transparent);
  padding: 1px 5px;
  border-radius: 3px;
  margin-left: 4px;
  vertical-align: middle;
}

/* ---- Comandas ---- */
/* Em comanda a tela inteira troca de cor (balcão = roxo, comanda = verde-azulado)
   para o operador não lançar item no lugar errado. */
.pdv-screen.is-tab {
  --primary: #0f766e;
  --primary-hover: #115e59;
  --primary-soft: #f0fdfa;
  --primary-soft-hover: #ccfbf1;
  --brand-gradient: linear-gradient(135deg, #0f766e, #115e59);
  --brand-gradient-hover: linear-gradient(135deg, #115e59, #134e4a);
  --brand-shadow-btn: 0 6px 16px rgba(15, 118, 110, 0.3);
  --brand-shadow-btn-hover: 0 8px 20px rgba(15, 118, 110, 0.38);
  --brand-input-ring: 0 0 0 3px rgba(15, 118, 110, 0.2);
  background: #f0fdfa;
}
.is-tab .pdv-contexts {
  background: #ccfbf1;
  border-bottom: none;
}
.is-tab .pdv-main,
.is-tab .pdv-items,
.is-tab .pdv-panel {
  background: transparent;
}
.pdv-tabbar {
  display: flex;
  align-items: center;
  gap: 14px;
  flex: none;
  padding: 10px 24px;
  background: var(--primary);
  color: #fff;
}
.pdv-tabbar-icon {
  display: grid;
  place-items: center;
  width: 42px;
  height: 42px;
  border-radius: var(--brand-radius-sm, 8px);
  background: rgba(255, 255, 255, 0.18);
  font-size: 19px;
  flex-shrink: 0;
}
.pdv-tabbar-info {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.pdv-tabbar-info small {
  font-size: 12px;
  font-weight: 600;
}
.pdv-tabbar-info strong {
  font-size: 22px;
  line-height: 1.2;
  font-weight: 800;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pdv-tabbar-sync {
  padding: 4px 10px;
  border-radius: 999px;
  background: rgba(0, 0, 0, 0.18);
  font-size: 12px;
  font-weight: 600;
  color: #fff;
  white-space: nowrap;
}
.pdv-tabbar .btn {
  background: #fff;
  border-color: #fff;
  color: var(--primary-hover);
}
.pdv-tabbar .btn:hover {
  background: var(--primary-soft-hover);
}
.pdv-tabbar-actions {
  display: flex;
  gap: 6px;
  margin-left: auto;
}
.pdv-footer-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
.pdv-tabbar-sync.is-error {
  border: none;
  background: #fff;
  color: var(--danger, #dc2626);
  cursor: pointer;
}

/* Abas: venda balcão + comandas abertas */
.pdv-contexts {
  display: flex;
  align-items: stretch;
  gap: 8px;
  padding: 10px 24px;
  border-bottom: 1px solid var(--border, #e5e7eb);
  background: var(--surface-hover, #f9fafb);
  flex-shrink: 0;
}
.pdv-contexts-list {
  display: flex;
  gap: 8px;
  min-width: 0;
  overflow-x: auto;
  scrollbar-width: thin;
}
.pdv-context {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 1px;
  flex: none;
  min-width: 104px;
  max-width: 190px;
  min-height: 46px;
  padding: 5px 14px;
  border: 1px solid var(--border, #d1d5db);
  border-radius: var(--brand-radius-sm, 8px);
  background: var(--surface, #fff);
  color: var(--text, #111827);
  text-align: left;
  cursor: pointer;
}
.pdv-context:hover {
  border-color: var(--primary, #4f46e5);
}
.pdv-context.is-active {
  border-color: var(--primary-hover, #4f46e5);
  background: var(--primary-hover, #4f46e5);
  color: #fff;
}
.pdv-context-name i {
  margin-right: 4px;
  font-size: 11px;
}
.pdv-context-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  font-weight: 700;
}
.pdv-context-sub {
  font-size: 12px;
  color: var(--text-secondary, #6b7280);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.pdv-context.is-active .pdv-context-sub {
  color: #e0e7ff;
}
.pdv-context,
.pdv-open-tab,
.pdv-tabs-btn {
  font-family: inherit;
}
.pdv-open-tab,
.pdv-tabs-btn {
  flex: none;
  padding: 0 14px;
  border: 1px dashed var(--border-strong, #d1d5db);
  border-radius: var(--brand-radius-sm, 8px);
  background: transparent;
  color: var(--text, #111827);
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
}
.pdv-tabs-btn {
  margin-left: auto;
  border-style: solid;
}
.pdv-open-tab:hover:not(:disabled),
.pdv-tabs-btn:hover {
  border-color: var(--primary, #4f46e5);
  color: var(--primary-hover, #4f46e5);
}
.pdv-open-tab:disabled {
  opacity: 0.5;
}
.pdv-tabs-count {
  display: inline-block;
  min-width: 18px;
  padding: 0 5px;
  margin-left: 2px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--primary, #4f46e5) 14%, transparent);
  color: var(--primary-hover, #4f46e5);
  font-size: 11px;
  font-weight: 800;
  text-align: center;
}
@media (max-width: 900px) {
  /* telas de toque: o espaço é dos itens, não dos atalhos de teclado */
  .pdv-panel-shortcuts {
    display: none;
  }
}
@media (max-width: 720px) {
  .pdv-contexts {
    flex-wrap: wrap;
    padding: 8px 12px;
  }
  .pdv-contexts-list {
    flex: 1 0 100%;
    scrollbar-width: none;
  }
  .pdv-open-tab,
  .pdv-tabs-btn {
    min-height: 38px;
  }
  .pdv-open-tab kbd,
  .pdv-tabbar kbd {
    display: none;
  }
  .pdv-tabbar {
    flex-wrap: wrap;
    gap: 8px 12px;
    padding: 10px 12px;
  }
  /* o rodapé já mostra itens, descontos e total */
  .pdv-panel,
  .pdv-footer-inline kbd,
  .pdv-footer-subtotal {
    display: none;
  }
  .pdv-footer-inline {
    flex-direction: column;
    align-items: stretch;
    gap: 10px;
  }
  .pdv-footer-left {
    gap: 8px;
  }
  .pdv-footer-right .pdv-finish {
    flex: 1;
    justify-content: center;
  }
}
@media print {
  .pdv-contexts {
    display: none !important;
  }
}
</style>
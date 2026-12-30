<script setup>
import { ref, computed, onMounted, onBeforeUnmount, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '@/api/client'
import { brl, brdateShort, maskMoney, moneyToDecimal } from '@/utils/format'
import { paymentIcon, paymentColor } from '@/utils/payment'
import AppShell from '@/components/AppShell.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import SaleEditModal from '@/views/SaleEditModal.vue'
import SaleReceiptModal from '@/views/SaleReceiptModal.vue'
import { printDanfe } from '@/utils/danfe'

const periods = [
  { key: 'hoje', label: 'Hoje', icon: 'fas fa-calendar-day' },
  { key: '7d', label: '7 dias', icon: 'fas fa-calendar-week' },
  { key: 'mes', label: 'Este mês', icon: 'fas fa-calendar' },
  { key: 'mes_anterior', label: 'Mês passado', icon: 'fas fa-calendar-minus' },
  { key: 'custom', label: 'Personalizado', icon: 'fas fa-calendar-days' },
]

/** Data local no formato YYYY-MM-DD (sem deslocamento de fuso). */
function isoDate(dateObj) {
  const y = dateObj.getFullYear()
  const m = String(dateObj.getMonth() + 1).padStart(2, '0')
  const d = String(dateObj.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

const TODAY_ISO = isoDate(new Date())
const MONTH_START_ISO = isoDate(new Date(new Date().getFullYear(), new Date().getMonth(), 1))

/** Segundos que os valores do topo ficam visíveis antes de esconder sozinho. */
const EYE_TIMEOUT_MS = 10000

const active = ref('hoje')
const showValues = ref(false)
const saleFilter = ref('todas')
const onlyCaixa = ref(false)
/** Usuário escolheu o filtro na mão → o padrão não deve sobrescrever. */
const filterTouched = ref(false)
const customStart = ref(MONTH_START_ISO)
const customEnd = ref(TODAY_ISO)
const customPanelOpen = ref(false)
const search = ref('')
const showAvulsa = ref(false)
const data = ref(null)
const loading = ref(false)
const saving = ref(false)
const page = ref(1)
const perPage = ref(20)
const pagination = computed(
  () => data.value?.pagination || { page: 1, per_page: 20, total: 0, pages: 1 }
)
let searchDebounce = null

const filterOptions = [
  { key: 'todas', label: 'Todas' },
  { key: 'ativas', label: 'Ativas' },
  { key: 'canceladas', label: 'Canceladas' },
]

const form = ref({
  date: new Date().toISOString().slice(0, 10),
  total: '',
  obs: '',
})

const expandedIds = ref(new Set())
const editManual = ref({ open: false, sale: null })
const editPdvId = ref(null)
const receiptSale = ref(null)
const cancelTarget = ref(null)
const fiscalPending = ref([])
const fiscalResending = ref(false)
const fiscalSale = ref(null)
const fiscalBusy = ref(false)
const fiscalCancelTarget = ref(null)

const editForm = ref({ date: '', total: '', obs: '' })

const currentPeriod = computed(() => (data.value?.periods || {})[active.value])

/** Resumo das vendas do caixa (calculado no backend sobre TODAS as vendas). */
const caixaSummary = computed(
  () => data.value?.caixa_summary || { total: 0, count: 0, days: 0, avg: 0 }
)

const caixaOpenedDate = computed(() => {
  const raw = data.value?.caixa?.opened_at
  return raw ? raw.slice(0, 10) : ''
})

/** Dias cobertos por cada período (para "X de Y dias"). */
const periodDays = computed(() => {
  const now = new Date()
  if (active.value === 'hoje') return 1
  if (active.value === '7d') return 7
  if (active.value === 'mes') return now.getDate()
  if (active.value === 'custom') {
    const start = parseIso(customStart.value)
    const end = parseIso(customEnd.value)
    if (!start || !end || end < start) return 1
    return Math.round((end - start) / 86400000) + 1
  }
  const prev = new Date(now.getFullYear(), now.getMonth(), 0)
  return prev.getDate()
})

/** Intervalo YYYY-MM-DD de um período. `null` = sem filtro de data. */
function periodRange(key) {
  const now = new Date()
  if (key === 'hoje') return { start: TODAY_ISO, end: TODAY_ISO }
  if (key === '7d') {
    const start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 6)
    return { start: isoDate(start), end: TODAY_ISO }
  }
  if (key === 'mes') return { start: MONTH_START_ISO, end: TODAY_ISO }
  if (key === 'mes_anterior') {
    const start = new Date(now.getFullYear(), now.getMonth() - 1, 1)
    const end = new Date(now.getFullYear(), now.getMonth(), 0)
    return { start: isoDate(start), end: isoDate(end) }
  }
  if (key === 'custom' && customStart.value && customEnd.value) {
    const start = customStart.value <= customEnd.value ? customStart.value : customEnd.value
    const end = customStart.value <= customEnd.value ? customEnd.value : customStart.value
    return { start, end }
  }
  return null
}

function parseIso(value) {
  if (!value) return null
  const [y, m, d] = String(value).split('-').map(Number)
  if (!y || !m || !d) return null
  return new Date(y, m - 1, d)
}

function brNum(value, digits = 1) {
  return Number(value).toFixed(digits).replace('.', ',')
}

/** Cards de indicadores (valor + dica secundária derivada dos dados). */
const kpis = computed(() => {
  const p = onlyCaixa.value ? caixaSummary.value : (currentPeriod.value || {})
  const total = Number(p.total || 0)
  const count = Number(p.count || 0)
  const days = Number(p.days || 0)
  return [
    {
      key: 'total',
      label: 'Total vendido',
      icon: 'fas fa-wallet',
      value: fmt(total),
      hint: count > 0 ? `ticket médio ${brl(total / count)}` : null,
    },
    {
      key: 'count',
      label: 'Nº de vendas',
      icon: 'fas fa-receipt',
      value: showValues.value ? String(count) : '•••',
      hint: days > 0 ? `${brNum(count / days)} por dia` : null,
    },
    {
      key: 'days',
      label: 'Dias com venda',
      icon: 'fas fa-calendar-check',
      value: showValues.value ? String(days) : '•••',
      hint: onlyCaixa.value
        ? (caixaOpenedDate.value ? `desde ${caixaOpenedDate.value}` : null)
        : `${days} de ${periodDays.value} dia${periodDays.value === 1 ? '' : 's'}`,
    },
    {
      key: 'avg',
      label: 'Média por dia',
      icon: 'fas fa-chart-line',
      value: fmt(p.avg),
      hint: null,
    },
  ]
})

const statusCounts = computed(
  () =>
    data.value?.status_counts || { todas: 0, ativas: 0, canceladas: 0 }
)

// O backend já devolve a página filtrada (status/busca/paginação).
const searchedSales = computed(() => data.value?.sales || [])

const caixaSessionsById = computed(() => {
  const map = {}
  for (const session of data.value?.caixa_sessions || []) {
    map[session.id] = session
  }
  return map
})

/** Há troca de caixa entre a venda acima e a venda no índice informado? */
function caixaBoundaryBefore(index) {
  const list = searchedSales.value
  if (index <= 0 || index >= list.length) return false
  return (list[index].caixa_id ?? null) !== (list[index - 1].caixa_id ?? null)
}

function fmtStamp(value) {
  if (!value) return ''
  const dt = new Date(String(value).replace(' ', 'T'))
  if (Number.isNaN(dt.getTime())) return value
  return dt.toLocaleString('pt-BR', {
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

/** Divisor: caixa de baixo (mais antigo) fechou e o de cima abriu. */
function caixaBoundaryLabel(index) {
  const list = searchedSales.value
  const below = caixaSessionsById.value[list[index].caixa_id]
  const above = caixaSessionsById.value[list[index - 1].caixa_id]
  const closed = below && below.closed_at
  const parts = [closed ? `Caixa fechado em ${fmtStamp(below.closed_at)}` : 'Sem caixa']
  if (above && above.opened_at) {
    parts.push(`novo caixa aberto em ${fmtStamp(above.opened_at)}`)
  }
  return parts.join(' · ')
}

function mask(event) {
  form.value.total = maskMoney(event.target.value)
}

function maskEdit(event) {
  editForm.value.total = maskMoney(event.target.value)
}

/** Resumo compacto da coluna de itens: "6 itens" + primeiro + restante. */
function itemsTitle(sale) {
  return (sale.items || []).map((item) => `${item.quantity}x ${item.name}`).join('\n')
}

function firstItemLabel(sale) {
  const items = sale.items || []
  const [first] = items
  if (!first) return ''
  const rest = items.length - 1
  return `${first.quantity}x ${first.name}${rest > 0 ? ` +${rest}` : ''}`
}

function expandKey(sale) {
  return `${sale.kind}-${sale.id}`
}

function isExpanded(sale) {
  return expandedIds.value.has(expandKey(sale))
}

function toggleExpand(sale) {
  const key = expandKey(sale)
  if (expandedIds.value.has(key)) {
    expandedIds.value.delete(key)
  } else {
    expandedIds.value.add(key)
  }
  expandedIds.value = new Set(expandedIds.value)
}

/** Padrão de visualização: "Caixa atual" se houver caixa aberto, senão "Hoje". */
function applyDefault() {
  if (data.value?.caixa?.open) {
    onlyCaixa.value = true
    active.value = ''
  } else {
    onlyCaixa.value = false
    active.value = 'hoje'
  }
}

async function load() {
  loading.value = true
  try {
    const params = new URLSearchParams()
    params.set('page', String(page.value))
    params.set('per_page', String(perPage.value))
    if (saleFilter.value !== 'todas') params.set('status', saleFilter.value)
    if (search.value.trim()) params.set('q', search.value.trim())
    if (onlyCaixa.value) {
      params.set('caixa', '1')
    } else if (filterTouched.value) {
      // Só filtra o histórico quando o usuário escolheu um período (o padrão
      // continua mostrando tudo, com os cards no período de referência).
      const range = periodRange(active.value)
      if (range) {
        params.set('start', range.start)
        params.set('end', range.end)
      }
    }
    data.value = await api.get('/sales?' + params.toString())
    page.value = data.value?.pagination?.page || 1
    if (!filterTouched.value) applyDefault()
  } finally {
    loading.value = false
  }
}

/** Notas fiscais deixadas pendentes pelo PDV (banner de reenvio). */
async function loadFiscalPending() {
  try {
    const response = await api.get('/fiscal/pendentes')
    fiscalPending.value = response.documents || []
  } catch {
    fiscalPending.value = []
  }
}

async function resendFiscalPending() {
  if (fiscalResending.value) return
  fiscalResending.value = true
  try {
    const result = await api.post('/fiscal/reenviar-pendentes', { limit: 50 })
    const authorized = result.authorized || 0
    const pending = result.pending || 0
    if (pending) {
      ElMessage.warning(`${authorized} autorizada(s); ${pending} ainda pendente(s).`)
    } else {
      ElMessage.success(`${authorized} nota(s) autorizada(s).`)
    }
    // O reenvio em lote pode mudar o badge de várias vendas: recarrega a
    // lista (e o banner) para a tela não ficar com status velho.
    await load()
    await loadFiscalPending()
  } catch (error) {
    ElMessage.error(error.message)
  } finally {
    fiscalResending.value = false
  }
}

// ---------- Nota fiscal da venda ----------
const FISCAL_LABELS = {
  pendente: 'Pendente',
  pendente_autorizacao: 'Pendente',
  autorizada: 'Autorizada',
  rejeitada: 'Rejeitada',
  denegada: 'Denegada',
  cancelada: 'Cancelada',
}

function fiscalLabel(sale) {
  if (sale.kind !== 'pdv') return ''
  if (!sale.fiscal) return 'Sem nota'
  return FISCAL_LABELS[sale.fiscal.status] || sale.fiscal.status
}

function fiscalBadgeClass(sale) {
  const status = sale.fiscal?.status
  if (!status) return 'is-none'
  if (status === 'autorizada') return 'is-authorized'
  if (status === 'pendente' || status === 'pendente_autorizacao') return 'is-pending'
  if (status === 'rejeitada' || status === 'denegada') return 'is-rejected'
  return 'is-cancelled'
}

function fiscalIcon(sale) {
  const status = sale.fiscal?.status
  if (!status) return 'fa-file-circle-plus'
  if (status === 'autorizada') return 'fa-circle-check'
  if (status === 'pendente' || status === 'pendente_autorizacao') return 'fa-clock'
  if (status === 'rejeitada' || status === 'denegada') return 'fa-triangle-exclamation'
  return 'fa-ban'
}

function fiscalNeedsRetry(sale) {
  return ['pendente', 'pendente_autorizacao', 'rejeitada', 'denegada'].includes(
    sale.fiscal?.status
  )
}

function openFiscal(sale) {
  fiscalSale.value = sale
}

function fiscalFromDocument(document) {
  return {
    id: document.id,
    status: document.status,
    has_xml: Boolean(document.has_xml),
    has_danfe: Boolean(document.has_danfe),
    error_message: document.error_message || '',
  }
}

function patchSaleFiscal(saleId, document) {
  const fiscal = fiscalFromDocument(document)
  const sale = (data.value?.sales || []).find(
    (item) => item.kind === 'pdv' && item.id === saleId
  )
  if (sale) sale.fiscal = fiscal
  if (fiscalSale.value?.id === saleId) fiscalSale.value.fiscal = fiscal
  return sale
}

async function emitFiscal(sale) {
  if (fiscalBusy.value) return
  fiscalBusy.value = true
  try {
    const result = await api.post('/fiscal/emitir', { order_id: sale.id })
    patchSaleFiscal(sale.id, result.document)
    if (result.ok) {
      ElMessage.success('NFC-e autorizada!')
    } else {
      ElMessage.warning(
        'Venda finalizada, mas a nota ficou com problema: ' +
          (result.message || 'tente reenviar.')
      )
    }
    await loadFiscalPending()
  } catch (error) {
    ElMessage.error(error.message)
  } finally {
    fiscalBusy.value = false
  }
}

async function resendFiscal(sale) {
  if (fiscalBusy.value) return
  fiscalBusy.value = true
  try {
    const result = await api.post(`/fiscal/${sale.fiscal.id}/reenviar`)
    patchSaleFiscal(sale.id, result.document)
    if (result.ok) {
      ElMessage.success('NFC-e autorizada!')
    } else {
      ElMessage.warning(
        'A nota continua com problema: ' + (result.message || 'tente de novo.')
      )
    }
    await loadFiscalPending()
  } catch (error) {
    ElMessage.error(error.message)
  } finally {
    fiscalBusy.value = false
  }
}

async function downloadFiscal(documentId, kind) {
  try {
    const response = await fetch(`/api/fiscal/${documentId}/${kind}`, {
      credentials: 'same-origin',
    })
    if (!response.ok) throw new Error('Não foi possível baixar o arquivo.')
    const blob = await response.blob()
    const extension =
      kind === 'xml' ? 'xml' : blob.type.includes('pdf') ? 'pdf' : 'html'
    const link = document.createElement('a')
    link.href = URL.createObjectURL(blob)
    link.download = `nfce-${documentId}.${extension}`
    link.click()
    URL.revokeObjectURL(link.href)
  } catch (error) {
    ElMessage.error(error.message)
  }
}

function askCancelFiscal(sale) {
  fiscalCancelTarget.value = sale
}

async function confirmCancelFiscal(reason) {
  const sale = fiscalCancelTarget.value
  if (!sale) return
  const justification = String(reason || '').trim()
  if (justification.length < 15) {
    ElMessage.warning('A justificativa precisa ter ao menos 15 caracteres.')
    return
  }
  fiscalCancelTarget.value = null
  fiscalBusy.value = true
  try {
    await api.post(`/fiscal/${sale.fiscal.id}/cancelar`, {
      justificativa: justification,
    })
    ElMessage.success('Nota fiscal cancelada.')
    fiscalSale.value = null
    await load()
    await loadFiscalPending()
  } catch (error) {
    ElMessage.error(error.message)
  } finally {
    fiscalBusy.value = false
  }
}

function goPage(target) {
  const pages = pagination.value.pages || 1
  page.value = Math.min(Math.max(1, target), pages)
  load()
}

function changePerPage(event) {
  perPage.value = Number(event.target.value) || 20
  page.value = 1
  load()
}

function selectSaleFilter(key) {
  saleFilter.value = key
  page.value = 1
  load()
}

function onSearchInput() {
  clearTimeout(searchDebounce)
  searchDebounce = setTimeout(() => {
    page.value = 1
    load()
  }, 300)
}

async function submit() {
  const total = moneyToDecimal(form.value.total)
  if (!form.value.date || total === null || total <= 0) {
    ElMessage.warning('Informe data e um total válido.')
    return
  }
  saving.value = true
  try {
    await api.post('/sales', {
      date: form.value.date,
      total: String(total),
      obs: form.value.obs,
    })
    form.value = {
      date: new Date().toISOString().slice(0, 10),
      total: '',
      obs: '',
    }
    page.value = 1
    await load()
    ElMessage.success('Venda lançada!')
  } catch (error) {
    ElMessage.error(error.message)
  } finally {
    saving.value = false
  }
}

function saleHasDanfe(sale) {
  return (
    sale.kind === 'pdv' &&
    sale.fiscal?.status === 'autorizada' &&
    Boolean(sale.fiscal?.has_danfe)
  )
}

async function printSale(sale) {
  // Nota autorizada: o documento oficial é o DANFE (PDF em formato cupom).
  if (saleHasDanfe(sale)) {
    try {
      const cfg = await api.get('/settings').catch(() => ({ settings: {} }))
      const widthMm = cfg.settings?.['receipt.width'] === '58' ? 58 : 80
      await printDanfe(sale.fiscal.id, { widthMm })
    } catch (error) {
      ElMessage.error(error.message)
    }
    return
  }
  receiptSale.value = sale
}

function openEditManual(sale) {
  editForm.value = {
    date: sale.date,
    total: maskMoney(String(Math.round(sale.total * 100))),
    obs: sale.obs || '',
  }
  editManual.value = { open: true, sale }
}

async function saveEditManual() {
  const sale = editManual.value.sale
  const total = moneyToDecimal(editForm.value.total)
  if (!editForm.value.date || total === null || total <= 0) {
    ElMessage.warning('Informe data e um total válido.')
    return
  }
  saving.value = true
  try {
    await api.put(`/sales/${sale.id}`, {
      date: editForm.value.date,
      total: String(total),
      obs: editForm.value.obs,
    })
    editManual.value = { open: false, sale: null }
    await load()
    ElMessage.success('Venda editada!')
  } catch (error) {
    ElMessage.error(error.message)
  } finally {
    saving.value = false
  }
}

// Nota autorizada (ou em autorização) trava a edição; a API também recusa.
function editLocked(sale) {
  return ['autorizada', 'pendente_autorizacao'].includes(sale.fiscal?.status)
}

function openEditPdv(sale) {
  if (editLocked(sale)) {
    ElMessage.warning(
      'Venda com NFC-e autorizada ou em autorização não pode ser editada. Cancele a venda e refaça.'
    )
    return
  }
  editPdvId.value = sale.id
}

function onPdvEdited() {
  editPdvId.value = null
  load()
}

function askCancel(sale) {
  cancelTarget.value = sale
}

async function confirmCancel(reason) {
  const sale = cancelTarget.value
  cancelTarget.value = null
  if (!sale) return
  const body = reason && String(reason).trim() ? { reason: String(reason).trim() } : {}
  try {
    if (sale.kind === 'pdv') {
      await api.post(`/sales/orders/${sale.id}/cancel`, body)
      ElMessage.success('Venda cancelada e estoque restaurado.')
    } else {
      await api.post(`/sales/${sale.id}/cancel`, body)
      ElMessage.success('Venda cancelada.')
    }
    await load()
  } catch (error) {
    ElMessage.error(error.message)
  }
}

function fmt(value) {
  return showValues.value ? brl(value) : 'R$ ••••'
}

let eyeTimer = null

function clearEyeTimer() {
  if (eyeTimer) {
    clearTimeout(eyeTimer)
    eyeTimer = null
  }
}

/** Revela os valores do topo e agenda o ocultamento automático (10s). */
function toggleEye() {
  showValues.value = !showValues.value
  clearEyeTimer()
  if (showValues.value) {
    eyeTimer = setTimeout(() => {
      showValues.value = false
      eyeTimer = null
    }, EYE_TIMEOUT_MS)
  }
}

function selectPeriod(key) {
  filterTouched.value = true
  onlyCaixa.value = false
  active.value = key
  customPanelOpen.value = key === 'custom'
  page.value = 1
  load()
}

/** Aplica o intervalo escolhido no painel "Personalizado". */
function applyCustomRange() {
  if (!customStart.value || !customEnd.value) {
    ElMessage.warning('Informe a data inicial e a data final.')
    return
  }
  if (customStart.value > customEnd.value) {
    ElMessage.warning('A data inicial precisa ser anterior à data final.')
    return
  }
  filterTouched.value = true
  onlyCaixa.value = false
  active.value = 'custom'
  customPanelOpen.value = true
  page.value = 1
  load()
}

function toggleCaixa() {
  if (!data.value?.caixa?.open) return
  filterTouched.value = true
  onlyCaixa.value = !onlyCaixa.value
  active.value = onlyCaixa.value ? '' : 'hoje'
  customPanelOpen.value = false
  page.value = 1
  load()
}

watch(
  () => data.value?.caixa?.open,
  (open) => {
    if (!open) {
      onlyCaixa.value = false
      if (!active.value) active.value = 'hoje'
    }
  }
)

onMounted(() => {
  load()
  loadFiscalPending()
})
onBeforeUnmount(clearEyeTimer)
</script>

<template>
  <AppShell>
    <div class="dashboard">
      <div class="page-header">
        <div>
          <h1 class="page-title">Vendas</h1>
          <p class="page-subtitle">Acompanhe suas vendas e registre lançamentos avulsos.</p>
        </div>
        <router-link class="btn-brand" to="/pdv">
          <i class="fas fa-cash-register"></i> Abrir PDV
        </router-link>
      </div>

      <div class="stats-toolbar">
        <div class="filter-segmented" role="group" aria-label="Período das métricas">
          <button
            type="button"
            class="caixa-filter"
            :class="{ 'is-active': onlyCaixa }"
            :disabled="!data?.caixa?.open"
            :title="data?.caixa?.open ? 'Mostrar apenas vendas do caixa aberto' : 'Nenhum caixa aberto'"
            @click="toggleCaixa"
          >
            <i class="fas fa-cash-register"></i> Caixa atual
          </button>
          <button
            v-for="p in periods"
            :key="p.key"
            type="button"
            :class="{ 'is-active': !onlyCaixa && active === p.key }"
            @click="selectPeriod(p.key)"
          >
            <i :class="p.icon"></i> {{ p.label }}
          </button>
        </div>
        <button
          type="button"
          class="btn btn-ghost btn-sm eye-toggle"
          :title="showValues ? 'Ocultar valores' : 'Mostrar valores'"
          :aria-pressed="showValues ? 'true' : 'false'"
          @click="toggleEye"
        >
          <i :class="showValues ? 'fas fa-eye' : 'fas fa-eye-slash'"></i>
          {{ showValues ? 'Ocultar valores' : 'Mostrar valores' }}
        </button>
      </div>

      <!-- Período personalizado: filtra cards e histórico -->
      <div
        v-if="customPanelOpen"
        class="custom-range"
        role="group"
        aria-label="Período personalizado"
      >
        <label class="custom-range-field">
          <span>De</span>
          <input v-model="customStart" type="date" :max="customEnd || undefined" />
        </label>
        <span class="custom-range-sep" aria-hidden="true">
          <i class="fas fa-arrow-right-long"></i>
        </span>
        <label class="custom-range-field">
          <span>Até</span>
          <input v-model="customEnd" type="date" :min="customStart || undefined" />
        </label>
        <button type="button" class="btn btn-primary btn-sm" @click="applyCustomRange">
          <i class="fas fa-filter"></i> Aplicar período
        </button>
      </div>

      <div v-if="loading && !data" class="sales-skeleton" aria-hidden="true">
        <div v-for="n in 6" :key="n" class="skeleton-row"></div>
      </div>
      <template v-else-if="data">
        <div v-if="fiscalPending.length" class="fiscal-banner" role="alert">
          <span class="fiscal-banner-icon"><i class="fas fa-file-invoice-dollar"></i></span>
          <div class="fiscal-banner-text">
            <strong>
              {{ fiscalPending.length }}
              {{ fiscalPending.length === 1 ? 'nota fiscal com problema' : 'notas fiscais com problema' }}
            </strong>
            <span>Vendas do PDV sem NFC-e autorizada. Reenvie para tentar de novo.</span>
            <ul class="fiscal-banner-list">
              <li v-for="doc in fiscalPending.slice(0, 3)" :key="doc.id">
                Venda #{{ doc.order_id }}
                <template v-if="doc.order && doc.order.total != null">· {{ brl(doc.order.total) }}</template>
                <template v-if="doc.error_message"> — {{ doc.error_message }}</template>
              </li>
              <li v-if="fiscalPending.length > 3">+ {{ fiscalPending.length - 3 }} outra(s)</li>
            </ul>
          </div>
          <button
            type="button"
            class="btn btn-outline fiscal-banner-action"
            :disabled="fiscalResending"
            @click="resendFiscalPending"
          >
            <i class="fas" :class="fiscalResending ? 'fa-circle-notch fa-spin' : 'fa-rotate-right'"></i>
            {{ fiscalResending ? 'Reenviando…' : 'Reenviar agora' }}
          </button>
        </div>

        <div class="stats-row">
          <div v-for="kpi in kpis" :key="kpi.key" class="stat-card">
            <div class="stat-top">
              <span class="icon-tile"><i :class="kpi.icon"></i></span>
              <span class="stat-label">{{ kpi.label }}</span>
            </div>
            <span class="stat-value">{{ kpi.value }}</span>
            <span v-if="kpi.hint" class="stat-hint">
              {{ showValues ? kpi.hint : '•••' }}
            </span>
          </div>
        </div>

        <div class="sales-form-card sales-collapse">
          <button
            type="button"
            class="sales-collapse-head"
            :aria-expanded="showAvulsa ? 'true' : 'false'"
            @click="showAvulsa = !showAvulsa"
          >
            <span class="collapse-icon"><i class="fas fa-plus"></i></span>
            <span class="collapse-text">
              <strong>Lançar venda avulsa</strong>
              <small>Registre uma venda sem produtos</small>
            </span>
            <i class="fas fa-chevron-down collapse-chevron" :class="{ open: showAvulsa }"></i>
          </button>
          <div class="sales-collapse-body" :class="{ open: showAvulsa }">
            <form class="sales-form" @submit.prevent="submit">
              <div class="form-field">
                <label for="sale_date">Data</label>
                <input id="sale_date" v-model="form.date" type="date" required />
              </div>
              <div class="form-field">
                <label for="sale_total">Total bruto</label>
                <input
                  id="sale_total"
                  :value="form.total"
                  type="text"
                  placeholder="R$ 0,00"
                  inputmode="decimal"
                  required
                  @input="mask"
                />
              </div>
              <div class="form-field">
                <label for="sale_obs">Observações (opcional)</label>
                <input id="sale_obs" v-model="form.obs" type="text" placeholder="Ex: feira, balcão..." />
              </div>
              <div class="sales-form-actions">
                <button type="submit" class="btn btn-primary" :disabled="saving">
                  <i class="fas fa-check"></i> {{ saving ? 'Lançando…' : 'Lançar' }}
                </button>
              </div>
            </form>
          </div>
        </div>

        <div class="table-card" :class="{ 'is-refreshing': loading }">
          <div class="table-card-head">
            <h2>
              Histórico de vendas
              <i v-if="loading" class="fas fa-circle-notch fa-spin refresh-spinner" aria-label="Atualizando"></i>
            </h2>
            <div class="table-head-tools">
              <div class="search-box">
                <i class="fas fa-search"></i>
                <input
                  v-model="search"
                  type="search"
                  placeholder="Buscar venda…"
                  aria-label="Buscar vendas por ID, observação ou pagamento"
                  @input="onSearchInput"
                />
              </div>
              <div class="filter-segmented sales-filter" role="group" aria-label="Filtrar vendas">
                <button
                  v-for="opt in filterOptions"
                  :key="opt.key"
                  type="button"
                  :class="{ 'is-active': saleFilter === opt.key }"
                  @click="selectSaleFilter(opt.key)"
                >
                  {{ opt.label }}
                  <span class="filter-count">{{ statusCounts[opt.key] }}</span>
                </button>
              </div>
            </div>
          </div>
          <div v-if="!searchedSales.length" class="empty-state">
            <i class="fas fa-cash-register"></i>
            <h3>Nenhuma venda {{ saleFilter === 'canceladas' ? 'cancelada' : 'encontrada' }}</h3>
            <p>Lance uma venda avulsa ou feche uma venda no PDV.</p>
          </div>
          <div v-else class="sales-list-scroll">
            <div class="sales-list">
            <div class="sales-list-header">
              <span>ID</span>
              <span>Valor</span>
              <span>Origem</span>
              <span>Fiscal</span>
              <span>Data / hora</span>
              <span>Itens</span>
              <span>Ações</span>
            </div>
            <template v-for="(sale, index) in searchedSales" :key="sale.kind + '-' + sale.id">
            <div v-if="caixaBoundaryBefore(index)" class="caixa-divider">
              <span class="caixa-divider-line"></span>
              <span class="caixa-divider-label">
                <i class="fas fa-cash-register"></i> {{ caixaBoundaryLabel(index) }}
              </span>
              <span class="caixa-divider-line"></span>
            </div>
            <div
              class="sale-row"
              :class="{ 'is-cancelled': sale.cancelled }"
            >
              <div class="sale-row-main">
                <span class="sale-id">#{{ sale.id }}</span>

                <span class="sale-value">
                  <i
                    class="sale-payment-icon"
                    :class="[paymentIcon(sale.payment), paymentColor(sale.payment)]"
                    :title="sale.payment || ''"
                  ></i>
                  {{ brl(sale.total) }}
                </span>

                <span class="sale-origin-cell">
                  <span v-if="sale.cancelled" class="sale-cancelled-badge">Cancelada</span>
                  <span :class="sale.kind === 'pdv' ? 'source-badge source-badge-pdv' : 'source-badge source-badge-manual'">
                    <i :class="sale.kind === 'pdv' ? 'fas fa-cash-register' : 'fas fa-hand-holding-usd'"></i>
                    {{ sale.kind === 'pdv' ? 'PDV' : 'Manual' }}
                  </span>
                </span>

                <span class="sale-fiscal-cell">
                  <button
                    v-if="sale.kind === 'pdv'"
                    type="button"
                    class="fiscal-badge sale-fiscal-btn"
                    :class="fiscalBadgeClass(sale)"
                    :title="sale.fiscal?.error_message || 'Abrir situação fiscal'"
                    @click="openFiscal(sale)"
                  >
                    <span class="fiscal-badge-icon">
                      <i class="fas" :class="fiscalIcon(sale)"></i>
                    </span>
                    <span class="fiscal-badge-label">{{ fiscalLabel(sale) }}</span>
                  </button>
                  <span v-else class="sale-fiscal-empty">—</span>
                </span>

                <span class="sale-date">
                  <span class="sale-date-line">
                    {{ brdateShort(sale.date) }}
                    <span v-if="sale.date === data.today" class="sale-today">hoje</span>
                  </span>
                  <span v-if="sale.time" class="sale-time">{{ sale.time }}</span>
                </span>

                <div class="sale-items">
                  <template v-if="sale.items.length">
                    <span
                      class="sale-items-summary"
                      :title="itemsTitle(sale)"
                    >
                      <strong>{{ sale.items.length }} {{ sale.items.length === 1 ? 'item' : 'itens' }}</strong>
                      <span class="sale-items-first">{{ firstItemLabel(sale) }}</span>
                    </span>
                    <button
                      v-if="sale.items.length > 3"
                      type="button"
                      class="sale-items-more"
                      @click="toggleExpand(sale)"
                    >
                      <i :class="isExpanded(sale) ? 'fas fa-chevron-up' : 'fas fa-chevron-down'"></i>
                      {{ isExpanded(sale) ? 'ver menos' : 'ver todos (' + sale.items.length + ')' }}
                    </button>
                  </template>
                  <span v-else class="sale-no-items">Sem itens</span>
                </div>

                <div class="sale-actions">
                  <button
                    type="button"
                    class="icon-btn"
                    :title="saleHasDanfe(sale) ? 'Imprimir DANFE' : 'Imprimir cupom'"
                    @click="printSale(sale)"
                  >
                    <i class="fas fa-print"></i>
                  </button>
                  <button
                    v-if="!sale.cancelled"
                    type="button"
                    class="icon-btn"
                    :class="{ 'is-locked': editLocked(sale) }"
                    :title="editLocked(sale) ? 'Venda com NFC-e: não pode ser editada' : 'Editar venda'"
                    @click="sale.kind === 'pdv' ? openEditPdv(sale) : openEditManual(sale)"
                  >
                    <i class="fas fa-pen"></i>
                  </button>
                  <button
                    v-if="!sale.cancelled"
                    type="button"
                    class="icon-btn is-danger"
                    title="Cancelar venda"
                    @click="askCancel(sale)"
                  >
                    <i class="fas fa-trash"></i>
                  </button>
                </div>
              </div>

              <div v-if="isExpanded(sale) && sale.items.length > 3" class="sale-items-expanded">
                <div v-for="item in sale.items" :key="item.name" class="sale-item-expanded">
                  <span>{{ item.name }}</span>
                  <strong>{{ item.quantity }}x</strong>
                </div>
              </div>
            </div>
            </template>
          </div>
          </div>

          <div class="pagination-bar">
            <span class="pagination-info">
              Página {{ pagination.page }} de {{ pagination.pages }} ·
              {{ pagination.total }} venda(s)
            </span>
            <label class="pagination-size">
              Por página
              <select :value="perPage" @change="changePerPage">
                <option :value="10">10</option>
                <option :value="20">20</option>
                <option :value="50">50</option>
              </select>
            </label>
            <div class="pagination-actions">
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                :disabled="pagination.page <= 1"
                @click="goPage(pagination.page - 1)"
              >
                <i class="fas fa-chevron-left"></i> Anterior
              </button>
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                :disabled="pagination.page >= pagination.pages"
                @click="goPage(pagination.page + 1)"
              >
                Próxima <i class="fas fa-chevron-right"></i>
              </button>
            </div>
          </div>
        </div>
      </template>
    </div>

    <div class="modal" :class="{ 'is-open': editManual.open }">
      <div class="modal-content modal-content-sm">
        <div class="modal-header">
          <h2>Editar venda #{{ editManual.sale?.id }}</h2>
          <button type="button" class="modal-close" aria-label="Fechar" @click="editManual = { open: false, sale: null }">&times;</button>
        </div>
        <form class="modal-form" @submit.prevent="saveEditManual">
          <div class="form-field">
            <label for="edit_date">Data</label>
            <input id="edit_date" v-model="editForm.date" type="date" required />
          </div>
          <div class="form-field">
            <label for="edit_total">Total bruto</label>
            <input id="edit_total" :value="editForm.total" type="text" placeholder="R$ 0,00" inputmode="decimal" required @input="maskEdit" />
          </div>
          <div class="form-field">
            <label for="edit_obs">Observações</label>
            <input id="edit_obs" v-model="editForm.obs" type="text" placeholder="Opcional..." />
          </div>
          <div class="modal-footer">
            <button type="button" class="btn btn-ghost modal-cancel" @click="editManual = { open: false, sale: null }">Cancelar</button>
            <button type="submit" class="btn btn-primary" :disabled="saving">
              <i class="fas fa-check"></i> {{ saving ? 'Salvando…' : 'Salvar' }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <SaleEditModal
      v-if="editPdvId"
      :order-id="editPdvId"
      @saved="onPdvEdited"
      @close="editPdvId = null"
    />

    <SaleReceiptModal
      v-if="receiptSale"
      :sale="receiptSale"
      @close="receiptSale = null"
    />

    <!-- Situação fiscal da venda -->
    <div v-if="fiscalSale" class="modal is-open">
      <div class="modal-content">
        <div class="modal-header">
          <h2><i class="fas fa-file-invoice-dollar"></i> Nota fiscal — Venda #{{ fiscalSale.id }}</h2>
          <button type="button" class="modal-close" aria-label="Fechar" @click="fiscalSale = null">&times;</button>
        </div>
        <div class="fiscal-modal-body">
          <div class="fiscal-modal-head">
            <span class="fiscal-badge" :class="fiscalBadgeClass(fiscalSale)">
              <span class="fiscal-badge-icon">
                <i class="fas" :class="fiscalIcon(fiscalSale)"></i>
              </span>
              <span class="fiscal-badge-label">{{ fiscalLabel(fiscalSale) }}</span>
            </span>
            <span class="fiscal-modal-sale">
              Venda #{{ fiscalSale.id }} · {{ brl(fiscalSale.total) }}
            </span>
          </div>
          <p v-if="fiscalSale.fiscal?.error_message" class="fiscal-modal-error">
            <i class="fas fa-triangle-exclamation"></i>
            {{ fiscalSale.fiscal.error_message }}
          </p>
          <p v-else-if="!fiscalSale.fiscal" class="fiscal-modal-note">
            Esta venda ainda não tem nota fiscal. Você pode emitir agora ou deixar sem nota.
          </p>
          <p v-else-if="fiscalSale.fiscal.status === 'autorizada'" class="fiscal-modal-note is-ok">
            <i class="fas fa-circle-check"></i>
            NFC-e autorizada pela SEFAZ. Baixe o XML ou o DANFE abaixo.
          </p>
          <p v-else class="fiscal-modal-note">
            A nota existe mas ainda não foi autorizada. Use “Reenviar” para tentar de novo.
          </p>
        </div>
        <div class="modal-footer fiscal-modal-footer">
          <button type="button" class="btn btn-ghost" @click="fiscalSale = null">Fechar</button>
          <button
            v-if="!fiscalSale.fiscal && !fiscalSale.cancelled"
            type="button"
            class="btn btn-primary"
            :disabled="fiscalBusy"
            @click="emitFiscal(fiscalSale)"
          >
            <i class="fas fa-file-circle-plus"></i>
            {{ fiscalBusy ? 'Emitindo…' : 'Emitir nota' }}
          </button>
          <button
            v-if="fiscalNeedsRetry(fiscalSale)"
            type="button"
            class="btn btn-primary"
            :disabled="fiscalBusy"
            @click="resendFiscal(fiscalSale)"
          >
            <i class="fas fa-rotate-right"></i>
            {{ fiscalBusy ? 'Reenviando…' : 'Reenviar' }}
          </button>
          <button
            v-if="fiscalSale.fiscal?.has_xml"
            type="button"
            class="btn btn-outline"
            @click="downloadFiscal(fiscalSale.fiscal.id, 'xml')"
          >
            <i class="fas fa-file-code"></i> XML
          </button>
          <button
            v-if="fiscalSale.fiscal?.has_danfe"
            type="button"
            class="btn btn-outline"
            @click="downloadFiscal(fiscalSale.fiscal.id, 'danfe')"
          >
            <i class="fas fa-file-lines"></i> DANFE
          </button>
          <button
            v-if="fiscalSale.fiscal?.status === 'autorizada' && !fiscalSale.cancelled"
            type="button"
            class="btn btn-danger"
            @click="askCancelFiscal(fiscalSale)"
          >
            <i class="fas fa-ban"></i> Cancelar nota
          </button>
        </div>
      </div>
    </div>

    <ConfirmDialog
      v-if="fiscalCancelTarget"
      title="Cancelar nota fiscal"
      :message="`Cancelar a NFC-e da venda #${fiscalCancelTarget.id}? A venda continua registrada.`"
      confirm-label="Cancelar nota"
      danger
      input-label="Justificativa (mínimo 15 caracteres)"
      input-placeholder="Ex: erro na emissão, dados incorretos..."
      @confirm="confirmCancelFiscal($event)"
      @cancel="fiscalCancelTarget = null"
    />

    <ConfirmDialog
      v-if="cancelTarget"
      title="Cancelar venda"
      :message="cancelTarget.kind === 'pdv'
        ? `Cancelar a venda #${cancelTarget.id}? O estoque dos itens será restaurado.`
        : `Excluir a venda #${cancelTarget.id}?`"
      confirm-label="Cancelar venda"
      danger
      input-label="Motivo (opcional)"
      input-placeholder="Ex: erro de lançamento, desistência..."
      @confirm="confirmCancel($event)"
      @cancel="cancelTarget = null"
    />
  </AppShell>
</template>

<style scoped>
/* Banner de notas fiscais pendentes */
.fiscal-banner {
  display: flex;
  align-items: flex-start;
  gap: 14px;
  padding: 14px 18px;
  margin-bottom: 16px;
  border: 1px solid #fcd34d;
  border-left: 4px solid #f59e0b;
  border-radius: var(--radius);
  background: #fffbeb;
}
.fiscal-banner-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  flex: 0 0 34px;
  border-radius: 50%;
  background: #fef3c7;
  color: #b45309;
  font-size: 15px;
}
.fiscal-banner-text {
  display: flex;
  flex-direction: column;
  gap: 3px;
  flex: 1;
  min-width: 0;
}
.fiscal-banner-text strong {
  font-size: 14px;
  color: #92400e;
}
.fiscal-banner-text > span {
  font-size: 13px;
  color: #a16207;
}
.fiscal-banner-list {
  margin: 4px 0 0;
  padding-left: 18px;
  font-size: 12px;
  color: #92400e;
}
.fiscal-banner-list li {
  line-height: 1.5;
}
.fiscal-banner-action {
  flex: 0 0 auto;
  align-self: center;
  border-color: #d97706;
  color: #b45309;
}
.fiscal-banner-action:hover:not(:disabled) {
  background: #fef3c7;
}

/* Badge fiscal na linha da venda */
.sale-fiscal-cell {
  display: inline-flex;
  justify-content: center;
}
.fiscal-badge {
  --badge-fg: #475569;
  --badge-ring: rgba(148, 163, 184, 0.45);
  --badge-icon-bg: linear-gradient(135deg, #cbd5e1, #94a3b8);
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 3px 11px 3px 3px;
  border: 1px solid var(--badge-ring);
  border-radius: 999px;
  background: linear-gradient(180deg, #ffffff, #f8fafc);
  color: var(--badge-fg);
  font-family: inherit;
  font-size: 11.5px;
  font-weight: 750;
  letter-spacing: 0.15px;
  line-height: 1.2;
  white-space: nowrap;
  box-shadow:
    0 1px 2px rgba(15, 23, 42, 0.06),
    inset 0 1px 0 rgba(255, 255, 255, 0.8);
}
.fiscal-badge-icon {
  display: inline-grid;
  place-items: center;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: var(--badge-icon-bg);
  color: #fff;
  font-size: 9.5px;
  box-shadow:
    0 1px 2px rgba(15, 23, 42, 0.18),
    inset 0 1px 0 rgba(255, 255, 255, 0.25);
}
.fiscal-badge-icon i {
  line-height: 1;
}
.fiscal-badge-label {
  padding-right: 1px;
}
.sale-fiscal-btn {
  cursor: pointer;
  transition:
    transform 120ms ease,
    box-shadow 150ms ease,
    filter 150ms ease;
}
.sale-fiscal-btn:hover {
  transform: translateY(-1px);
  box-shadow:
    0 4px 10px -2px var(--badge-ring),
    inset 0 1px 0 rgba(255, 255, 255, 0.8);
  filter: saturate(1.05);
}
.sale-fiscal-btn:active {
  transform: translateY(0);
}
.sale-fiscal-btn:focus-visible {
  outline: none;
  box-shadow: var(--focus-ring);
}
.fiscal-badge.is-none {
  --badge-fg: #64748b;
  --badge-ring: #dbe3ec;
  --badge-icon-bg: linear-gradient(135deg, #cbd5e1, #94a3b8);
  background: linear-gradient(180deg, #ffffff, #f8fafc);
}
.fiscal-badge.is-cancelled {
  --badge-fg: #6b7280;
  --badge-ring: #e5e7eb;
  --badge-icon-bg: linear-gradient(135deg, #d1d5db, #9ca3af);
  background: linear-gradient(180deg, #fafafa, #f3f4f6);
}
.fiscal-badge.is-pending {
  --badge-fg: #92400e;
  --badge-ring: #fde68a;
  --badge-icon-bg: linear-gradient(135deg, #fbbf24, #f59e0b);
  background: linear-gradient(180deg, #fffdf5, #fef3c7);
  box-shadow:
    0 1px 2px rgba(180, 83, 9, 0.1),
    inset 0 1px 0 rgba(255, 255, 255, 0.9);
}
.fiscal-badge.is-authorized {
  --badge-fg: #047857;
  --badge-ring: #a7f3d0;
  --badge-icon-bg: linear-gradient(135deg, #34d399, #059669);
  background: linear-gradient(180deg, #f3fef9, #d1fae5);
  box-shadow:
    0 1px 2px rgba(4, 120, 87, 0.1),
    inset 0 1px 0 rgba(255, 255, 255, 0.85);
}
.fiscal-badge.is-rejected {
  --badge-fg: #b91c1c;
  --badge-ring: #fecaca;
  --badge-icon-bg: linear-gradient(135deg, #f87171, #dc2626);
  background: linear-gradient(180deg, #fff7f7, #fee2e2);
  box-shadow:
    0 1px 2px rgba(185, 28, 28, 0.1),
    inset 0 1px 0 rgba(255, 255, 255, 0.85);
}
.sale-fiscal-empty {
  color: var(--text-muted);
}

/* Modal da nota fiscal */
.fiscal-modal-body {
  padding: 20px 24px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.fiscal-modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.fiscal-modal-sale {
  font-size: 13px;
  color: var(--text-secondary);
}
.fiscal-modal-note,
.fiscal-modal-error {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin: 0;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  font-size: 13px;
  line-height: 1.5;
}
.fiscal-modal-note {
  background: var(--surface-hover);
  color: var(--text-secondary);
}
.fiscal-modal-note.is-ok {
  background: #ecfdf5;
  color: #047857;
}
.fiscal-modal-error {
  background: #fef2f2;
  color: #b91c1c;
}
.fiscal-modal-footer {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  align-items: center;
  gap: 8px;
}
.fiscal-modal-footer .btn-ghost {
  margin-right: auto;
}

.muted {
  color: var(--text-muted);
  padding: 24px 4px;
}

/* Skeleton de carregamento inicial */
.sales-skeleton {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 16px;
}
.skeleton-row {
  height: 46px;
  border-radius: 8px;
  background: linear-gradient(
    90deg,
    var(--surface-hover, #f3f4f6) 25%,
    rgba(0, 0, 0, 0.04) 37%,
    var(--surface-hover, #f3f4f6) 63%
  );
  background-size: 400% 100%;
  animation: skeleton-shimmer 1.2s ease-in-out infinite;
}
@keyframes skeleton-shimmer {
  0% { background-position: 100% 50%; }
  100% { background-position: 0 50%; }
}

/* Atualizando (paginação/busca) sem sumir a lista */
.refresh-spinner {
  margin-left: 8px;
  font-size: 13px;
  color: var(--primary);
}
.table-card.is-refreshing .sales-list-scroll,
.table-card.is-refreshing .empty-state {
  opacity: 0.55;
  transition: opacity 0.15s ease;
}

/* Paginação */
.pagination-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 12px 16px;
  border-top: 1px solid var(--border);
}
.pagination-info {
  font-size: 13px;
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}
.pagination-size {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--text-secondary);
}
.pagination-size select {
  padding: 4px 8px;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 13px;
  background: var(--surface);
}
.pagination-actions {
  display: inline-flex;
  gap: 8px;
}
.icon-btn.is-locked {
  opacity: 0.45;
  cursor: not-allowed;
}
</style>
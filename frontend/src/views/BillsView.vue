<script setup>
import { ref, computed, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { ElMessage } from 'element-plus'
import JsBarcode from 'jsbarcode'
import qrcode from 'qrcode-generator'
import { api } from '@/api/client'
import { brl, brdate, brdateShort, maskMoney, moneyToDecimal } from '@/utils/format'
import { normalizeForSearch } from '@/utils/normalize'
import AppShell from '@/components/AppShell.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'

const data = ref(null)
const loading = ref(false)
const saving = ref(false)
const showModal = ref(false)
const editing = ref(null)

const search = ref('')
const tab = ref('open') // 'open' = a pagar | 'paid' = pagas
const sortBy = ref('due')

const detailsModal = ref(false)
const detailsBill = ref(null)
const deleteTarget = ref(null)

function openDetails(bill) {
  detailsBill.value = bill
  detailsModal.value = true
}

const openMenuId = ref(null)
const menuPos = ref({ top: 0, left: 0 })

const menuBill = computed(() =>
  (data.value?.bills || []).find((b) => b.id === openMenuId.value) || null
)

function toggleMenu(bill, event) {
  if (openMenuId.value === bill.id) {
    closeMenu()
    return
  }
  const rect = event?.currentTarget?.getBoundingClientRect()
  let top = 80
  let left = Math.max(8, window.innerWidth - 216)
  if (rect) {
    const PANEL_W = 200
    const PANEL_H = 200
    const up = window.innerHeight - rect.bottom < PANEL_H + 12 && rect.top > PANEL_H + 12
    top = up ? rect.top - PANEL_H - 6 : rect.bottom + 6
    left = Math.max(8, Math.min(rect.right - PANEL_W, window.innerWidth - PANEL_W - 8))
  }
  menuPos.value = { top, left }
  openMenuId.value = bill.id
}

function closeMenu() {
  openMenuId.value = null
}

function onKeydown(event) {
  if (event.key === 'Escape') closeMenu()
}

// ---------- Autofill a partir do código de barras ----------
function checkDvGeral(code) {
  if (code.length !== 44) return false
  const dvPos = code[0] === '8' ? 3 : 4
  const base = code.slice(0, dvPos) + code.slice(dvPos + 1)
  let sum = 0
  for (let i = 0; i < base.length; i++) {
    sum += parseInt(base[base.length - 1 - i], 10) * (i % 8 + 2)
  }
  const resto = sum % 11
  const dv = resto === 0 || resto === 1 ? 0 : 11 - resto
  return dv === parseInt(code[dvPos], 10)
}

function decodeBarcode(raw) {
  const code = toBarcode(raw)
  if (!code || !checkDvGeral(code)) return null
  const result = { value: null, vencimento: null }

  if (code[0] === '8') {
    if (code[2] === '6' || code[2] === '8') {
      result.value = parseInt(code.slice(4, 15), 10) / 100
    }
    const y = parseInt(code.slice(19, 23), 10)
    const m = parseInt(code.slice(23, 25), 10)
    const d = parseInt(code.slice(25, 27), 10)
    if (y >= 1 && m >= 1 && m <= 12 && d >= 1 && d <= 31) {
      result.vencimento =
        String(y).padStart(4, '0') + '-' + String(m).padStart(2, '0') + '-' + String(d).padStart(2, '0')
    }
  } else {
    result.value = parseInt(code.slice(9, 19), 10) / 100
    const factor = parseInt(code.slice(5, 9), 10)
    if (factor >= 1000 && factor <= 9999) {
      const ms = Date.UTC(1997, 9, 7) + (factor - 1000) * 86400000
      result.vencimento = new Date(ms).toISOString().slice(0, 10)
    }
  }
  return result
}

function shouldAutofillDate(isoDate) {
  if (!isoDate) return false
  const d = new Date(isoDate + 'T00:00:00')
  if (Number.isNaN(d.getTime())) return false
  const today = new Date()
  today.setHours(0, 0, 0, 0)
  const limit = new Date(today)
  limit.setDate(limit.getDate() - 7)
  return d >= limit
}

function onBarcodeInput() {
  const decoded = decodeBarcode(form.value.bar_code)
  if (!decoded) return
  if (decoded.value !== null && !form.value.value) {
    form.value.value = maskMoney(String(Math.round(decoded.value * 100)))
  }
  if (shouldAutofillDate(decoded.vencimento) && !form.value.due_date) {
    form.value.due_date = decoded.vencimento
  }
}

const form = ref({
  value: '',
  due_date: '',
  reference: '',
  suplyer: '',
  supplier_id: null,
  account_id: '',
  pix_key: '',
  obs: '',
  bar_code: '',
  status: false,
})

const STATUS_LABELS = {
  paga: 'Paga',
  vencida: 'Vencida',
  hoje: 'Vence hoje',
  amanha: 'Vence amanhã',
  semvenc: 'Sem vencimento',
  pendente: 'Pendente',
}

const MONTH_NAMES = [
  'Janeiro', 'Fevereiro', 'Março', 'Abril', 'Maio', 'Junho',
  'Julho', 'Agosto', 'Setembro', 'Outubro', 'Novembro', 'Dezembro',
]

const isPaid = (bill) => bill.status === 'paga'
const paidValue = (bill) => bill.value_from_payment || bill.value || 0

/** Dias até o vencimento pelo "hoje" do servidor (negativo = vencida). */
function daysUntil(bill) {
  if (!bill.due_date) return null
  return Math.round((Date.parse(bill.due_date) - Date.parse(data.value.today)) / 86400000)
}

function dueText(bill) {
  const days = daysUntil(bill)
  if (days === null) return ''
  if (days === 0) return 'Vence hoje'
  if (days === 1) return 'Vence amanhã'
  if (days > 1) return `Em ${days} dias`
  return days === -1 ? 'Venceu ontem' : `Vencida há ${-days} dias`
}

function sumBy(bills, getValue) {
  return Math.round(bills.reduce((sum, bill) => sum + getValue(bill), 0) * 100) / 100
}

const matchingBills = computed(() => {
  const term = normalizeForSearch(search.value.trim())
  const bills = data.value?.bills || []
  if (!term) return bills
  return bills.filter((bill) =>
    normalizeForSearch(
      [bill.reference, bill.supplier_name, bill.category, bill.bill_type, bill.obs, bill.bar_code]
        .filter(Boolean)
        .join(' ')
    ).includes(term)
  )
})
const openBills = computed(() => matchingBills.value.filter((b) => !isPaid(b)))
const paidBills = computed(() => matchingBills.value.filter(isPaid))

const SORTERS = {
  due: (a, b) => (a.due_date || '9999').localeCompare(b.due_date || '9999'),
  value: (a, b) => (b.value || 0) - (a.value || 0),
  reference: (a, b) => (a.reference || '').localeCompare(b.reference || ''),
}

const OPEN_GROUPS = [
  { id: 'overdue', label: 'Vencidas', match: (d) => d !== null && d < 0 },
  { id: 'today', label: 'Vence hoje', match: (d) => d === 0 },
  { id: 'week', label: 'Próximos 7 dias', match: (d) => d !== null && d >= 1 && d <= 7 },
  { id: 'later', label: 'Mais adiante', match: (d) => d !== null && d > 7 },
  { id: 'nodate', label: 'Sem vencimento', match: (d) => d === null },
]

const openGroups = computed(() =>
  OPEN_GROUPS.map(({ id, label, match }) => {
    const bills = openBills.value
      .filter((b) => match(daysUntil(b)))
      .sort(SORTERS[sortBy.value])
    return { id, label, bills, total: sumBy(bills, (b) => b.value || 0) }
  }).filter((group) => group.bills.length)
)

/** Pagas agrupadas pelo mês do pagamento, da mais recente para a mais antiga. */
const paidGroups = computed(() => {
  const groups = new Map()
  const sorted = [...paidBills.value].sort((a, b) => (b.payday || '').localeCompare(a.payday || ''))
  for (const bill of sorted) {
    const month = (bill.payday || '').slice(0, 7)
    if (!groups.has(month)) groups.set(month, [])
    groups.get(month).push(bill)
  }
  return [...groups].map(([month, bills]) => ({
    id: month || 'nodate',
    label: month
      ? `${MONTH_NAMES[Number(month.slice(5)) - 1]} de ${month.slice(0, 4)}`
      : 'Sem data de pagamento',
    bills,
    total: sumBy(bills, paidValue),
  }))
})

const groups = computed(() => (tab.value === 'open' ? openGroups.value : paidGroups.value))

// Resumo: não muda com a busca.
const weekTotal = computed(() => {
  const bills = (data.value?.bills || []).filter((b) => {
    const days = isPaid(b) ? null : daysUntil(b)
    return days !== null && days >= 0 && days <= 7
  })
  return sumBy(bills, (b) => b.value || 0)
})

function openNew() {
  editing.value = null
  form.value = {
    value: '',
    due_date: '',
    reference: '',
    suplyer: '',
    supplier_id: null,
    account_id: '',
    pix_key: '',
    obs: '',
    bar_code: '',
    status: false,
  }
  showModal.value = true
}

function openEdit(bill) {
  editing.value = bill
  form.value = {
    value: maskMoney(String(Math.round(bill.value * 100))),
    due_date: bill.due_date || '',
    reference: bill.reference || '',
    suplyer: bill.suplyer || '',
    supplier_id: bill.supplier_id || null,
    account_id: bill.account_id ? String(bill.account_id) : '',
    pix_key: bill.pix_key || '',
    obs: bill.obs || '',
    bar_code: bill.bar_code || '',
    status: bill.status === 'paga',
  }
  showModal.value = true
}

function mask(event) {
  form.value.value = maskMoney(event.target.value)
}

async function load() {
  loading.value = true
  try {
    data.value = await api.get('/bills')
  } catch (error) {
    ElMessage.error(error.message)
  } finally {
    loading.value = false
  }
}

async function submit() {
  const value = moneyToDecimal(form.value.value)
  if (!form.value.due_date || value === null || value <= 0) {
    ElMessage.warning('Informe um valor e um vencimento válidos.')
    return
  }
  saving.value = true
  try {
    const payload = {
      value: String(value),
      due_date: form.value.due_date,
      reference: form.value.reference,
      suplyer: form.value.suplyer,
      supplier_id: form.value.supplier_id,
      account_id: form.value.account_id || null,
      pix_key: form.value.pix_key,
      obs: form.value.obs,
      bar_code: form.value.bar_code,
      status: form.value.status,
    }
    if (editing.value) {
      data.value = await api.put(`/bills/${editing.value.id}`, payload)
    } else {
      data.value = await api.post('/bills', payload)
    }
    showModal.value = false
    ElMessage.success(editing.value ? 'Conta atualizada!' : 'Conta cadastrada!')
  } catch (error) {
    ElMessage.error(error.message)
  } finally {
    saving.value = false
  }
}

async function confirmDelete() {
  const bill = deleteTarget.value
  deleteTarget.value = null
  if (!bill) return
  try {
    data.value = await api.del(`/bills/${bill.id}`)
    ElMessage.success('Conta excluída.')
  } catch (error) {
    ElMessage.error(error.message)
  }
}

const payModal = ref(false)
const payingBill = ref(null)
const activePayTab = ref('barcode')
const barcodeEmpty = ref(false)
const pixCopyCola = ref('')
const copyFeedback = ref('')

const barcodeSvg = ref(null)
const pixQrSvg = ref(null)

const payBarcode = computed(() => payingBill.value?.bar_code || '')
const payPixKey = computed(() => payingBill.value?.pix_key || '')
const payPixPayload = computed(() => payingBill.value?.pix_payload || '')
const payPixImage = computed(() => payingBill.value?.pix_image || '')
const hasPix = computed(() => !!(payPixKey.value || payPixPayload.value || payPixImage.value))
const hasBarcode = computed(() => !!payBarcode.value)

const linhaDigitavel = computed(() => {
  const d = digitsOnly(payBarcode.value)
  if (d.length === 48) return d.match(/.{12}/g).join(' ')
  if (d.length === 47) {
    return [
      d.slice(0, 5) + '.' + d.slice(5, 10),
      d.slice(10, 15) + '.' + d.slice(15, 21),
      d.slice(21, 26) + '.' + d.slice(26, 32),
      d.slice(32),
    ].join(' ')
  }
  return d || '—'
})

function digitsOnly(text) {
  return String(text || '').replace(/\D/g, '')
}

function toBarcode(raw) {
  const digits = digitsOnly(raw)
  if (digits.length === 47) {
    return (
      digits.slice(0, 4) + digits[32] + digits.slice(33) +
      digits.slice(4, 9) + digits.slice(10, 20) + digits.slice(21, 31)
    )
  }
  if (digits.length === 48) {
    return (
      digits.slice(0, 11) + digits.slice(12, 23) + digits.slice(24, 35) + digits.slice(36, 47)
    )
  }
  if (digits.length === 44) return digits
  return null
}

function renderPayBarcode() {
  const svg = barcodeSvg.value
  if (!svg) return
  svg.innerHTML = ''
  const digits = digitsOnly(payBarcode.value)
  const normalized = toBarcode(digits)
  const barcode44 = normalized || (digits.length === 44 ? digits : '')
  if (!barcode44) {
    barcodeEmpty.value = true
    return
  }
  barcodeEmpty.value = false
  const totalModules = 425
  const parent = svg.parentElement
  const maxWidth = parent && parent.clientWidth ? parent.clientWidth - 24 : window.innerWidth - 80
  const module = Math.max(2, Math.min(Math.floor(maxWidth / totalModules), 6))
  JsBarcode(svg, barcode44, {
    format: 'ITF',
    displayValue: false,
    width: module,
    height: Math.round(module * 47.5),
    margin: module * 10,
  })
}

function crc16Pix(text) {
  let crc = 0xffff
  for (let i = 0; i < text.length; i++) {
    crc ^= text.charCodeAt(i) << 8
    for (let j = 0; j < 8; j++) {
      crc = crc & 0x8000 ? ((crc << 1) ^ 0x1021) & 0xffff : (crc << 1) & 0xffff
    }
  }
  return crc.toString(16).toUpperCase().padStart(4, '0')
}

function emvField(id, value) {
  return id + String(value.length).padStart(2, '0') + value
}

function ascii(text) {
  return String(text)
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[^A-Za-z0-9 ]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .toUpperCase()
}

function randomTxid() {
  const chars = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'
  let out = ''
  for (let i = 0; i < 8; i++) out += chars[Math.floor(Math.random() * chars.length)]
  return out
}

function buildPixPayload(key, amount, name, city) {
  const merchantInfo = emvField('00', 'br.gov.bcb.pix') + emvField('01', key)
  let payload =
    emvField('00', '01') +
    emvField('26', merchantInfo) +
    emvField('52', '0000') +
    emvField('53', '986') +
    emvField('54', amount.toFixed(2)) +
    emvField('58', 'BR') +
    emvField('59', name) +
    emvField('60', city) +
    emvField('62', emvField('05', randomTxid()))
  return payload + '6304' + crc16Pix(payload + '6304')
}

function renderPixQr(text) {
  const svg = pixQrSvg.value
  if (!svg) return
  svg.innerHTML = ''
  const qr = qrcode(0, 'M')
  qr.addData(text)
  qr.make()
  svg.innerHTML = qr.createSvgTag({ cellSize: 8, margin: 2, scalable: true })
}

function renderPix() {
  const value = payingBill.value?.value
  if (payPixImage.value) {
    pixCopyCola.value = payPixPayload.value
    return
  }
  if (payPixPayload.value) {
    pixCopyCola.value = payPixPayload.value
    renderPixQr(payPixPayload.value)
    return
  }
  if (payPixKey.value && value && value > 0) {
    const name = (ascii(payingBill.value?.supplier_name) || 'RECEBEDOR').slice(0, 25)
    const payload = buildPixPayload(payPixKey.value, value, name, 'BRASILIA')
    pixCopyCola.value = payload
    renderPixQr(payload)
    return
  }
  pixCopyCola.value = ''
}

function openPay(bill) {
  payingBill.value = bill
  activePayTab.value = hasPix.value ? 'pix' : 'barcode'
  copyFeedback.value = ''
  payModal.value = true
  nextTick(() => {
    renderPayBarcode()
    if (hasPix.value) renderPix()
  })
}

function switchPayTab(tab) {
  activePayTab.value = tab
}

async function copyText(text, label) {
  if (!text) return
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
    } else {
      const input = document.createElement('textarea')
      input.value = text
      input.style.position = 'fixed'
      input.style.opacity = '0'
      document.body.appendChild(input)
      input.select()
      document.execCommand('copy')
      document.body.removeChild(input)
    }
    copyFeedback.value = label
    setTimeout(() => {
      if (copyFeedback.value === label) copyFeedback.value = ''
    }, 1500)
  } catch {
    ElMessage.error('Não foi possível copiar.')
  }
}

async function confirmPay() {
  if (!payingBill.value || saving.value) return
  saving.value = true
  try {
    data.value = await api.post(`/bills/${payingBill.value.id}/pay`)
    payModal.value = false
    ElMessage.success('Conta marcada como paga!')
  } catch (error) {
    ElMessage.error(error.message)
  } finally {
    saving.value = false
  }
}

onMounted(() => {
  load()
  document.addEventListener('keydown', onKeydown)
  window.addEventListener('scroll', closeMenu, true)
  window.addEventListener('resize', closeMenu)
})

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeydown)
  window.removeEventListener('scroll', closeMenu, true)
  window.removeEventListener('resize', closeMenu)
})
</script>

<template>
  <AppShell>
    <div class="dashboard">
      <div class="page-header">
        <div>
          <h1 class="page-title">Contas a pagar</h1>
          <p class="page-subtitle">O que está vencido, o que vence agora e o que já foi pago.</p>
        </div>
        <button type="button" class="btn-brand" @click="openNew">
          <i class="fas fa-plus"></i> Nova conta
        </button>
      </div>

      <div v-if="loading" class="muted">Carregando…</div>
      <template v-else-if="data">
        <div class="stats-row">
          <div class="stat-card">
            <span class="stat-label">Total a pagar</span>
            <span class="stat-value">{{ brl(data.stats.open) }}</span>
          </div>
          <div class="stat-card">
            <span class="stat-label">Vencidas</span>
            <span class="stat-value" :class="{ 'stat-value-danger': data.stats.overdue > 0 }">
              {{ brl(data.stats.overdue) }}
            </span>
          </div>
          <div class="stat-card">
            <span class="stat-label">De hoje até 7 dias</span>
            <span class="stat-value">{{ brl(weekTotal) }}</span>
          </div>
          <div class="stat-card">
            <span class="stat-label">Pagas este mês</span>
            <span class="stat-value stat-value-success">{{ brl(data.stats.paid_month) }}</span>
          </div>
        </div>

        <div class="products-toolbar">
          <div class="bills-tabs" role="group" aria-label="Mostrar contas">
            <button
              type="button"
              :class="{ 'is-active': tab === 'open' }"
              :aria-pressed="tab === 'open'"
              @click="tab = 'open'"
            >
              A pagar <span class="bills-tab-count">{{ openBills.length }}</span>
            </button>
            <button
              type="button"
              :class="{ 'is-active': tab === 'paid' }"
              :aria-pressed="tab === 'paid'"
              @click="tab = 'paid'"
            >
              Pagas <span class="bills-tab-count">{{ paidBills.length }}</span>
            </button>
          </div>
          <div class="search-box products-search-box">
            <i class="fas fa-search"></i>
            <input
              v-model="search"
              type="text"
              placeholder="Buscar por fornecedor, descrição..."
              aria-label="Buscar contas"
            />
            <button
              v-if="search"
              type="button"
              class="search-clear"
              aria-label="Limpar busca"
              @click="search = ''"
            >
              <i class="fas fa-times"></i>
            </button>
          </div>
          <select
            v-if="tab === 'open'"
            v-model="sortBy"
            class="toolbar-select toolbar-select-sort"
            aria-label="Ordenar por"
          >
            <option value="due">Ordenar por vencimento</option>
            <option value="value">Ordenar por maior valor</option>
            <option value="reference">Ordenar por descrição</option>
          </select>
        </div>
        <div
          v-if="openMenuId !== null"
          class="popover-overlay"
          @click="closeMenu()"
        ></div>

        <section
          v-for="group in groups"
          :key="group.id"
          class="bill-group"
          :class="'is-' + group.id"
        >
          <header class="bill-group-head">
            <h2>{{ group.label }}</h2>
            <span class="bill-group-count">
              {{ group.bills.length }} {{ group.bills.length === 1 ? 'conta' : 'contas' }}
            </span>
            <strong>{{ brl(group.total) }}</strong>
          </header>
          <ul class="bill-list">
            <li v-for="bill in group.bills" :key="bill.id" class="bill-row">
              <div class="bill-main">
                <span class="bill-title">{{ bill.reference || 'Sem descrição' }}</span>
                <span
                  v-if="bill.supplier_name || bill.category || bill.bill_type"
                  class="bill-sub"
                >
                  {{ [bill.supplier_name, bill.category || bill.bill_type].filter(Boolean).join(' · ') }}
                </span>
              </div>
              <div class="bill-when">
                <template v-if="tab === 'paid'">
                  <span>{{ bill.payday ? 'Paga em ' + brdateShort(bill.payday) : 'Paga' }}</span>
                  <span v-if="bill.due_date" class="bill-sub">Venceu em {{ brdateShort(bill.due_date) }}</span>
                </template>
                <template v-else-if="bill.due_date">
                  <span class="bill-due">{{ dueText(bill) }}</span>
                  <span class="bill-sub">{{ brdateShort(bill.due_date) }}</span>
                </template>
              </div>
              <span class="bill-value">{{ brl(tab === 'paid' ? paidValue(bill) : bill.value) }}</span>
              <button
                v-if="tab === 'open'"
                type="button"
                class="btn btn-sm bill-pay"
                :class="['overdue', 'today'].includes(group.id) ? 'btn-primary' : 'btn-outline'"
                :aria-label="`Pagar ${bill.reference || 'conta sem descrição'}`"
                @click="openPay(bill)"
              >
                Pagar
              </button>
              <div class="row-menu">
                <button
                  type="button"
                  class="icon-btn"
                  title="Ações"
                  :aria-label="`Ações da conta ${bill.reference || bill.id}`"
                  :aria-expanded="openMenuId === bill.id ? 'true' : 'false'"
                  @click="toggleMenu(bill, $event)"
                >
                  <i class="fas fa-ellipsis-v"></i>
                </button>
              </div>
            </li>
          </ul>
        </section>

        <div v-if="!groups.length" class="table-card empty-state">
          <template v-if="search.trim()">
            <i class="fas fa-search"></i>
            <h3>Nenhuma conta encontrada</h3>
            <p v-if="tab === 'open' && paidBills.length">A busca encontrou resultados em Pagas.</p>
            <p v-else-if="tab === 'paid' && openBills.length">A busca encontrou resultados em A pagar.</p>
            <p v-else>Tente outro fornecedor ou descrição.</p>
          </template>
          <template v-else-if="tab === 'paid'">
            <i class="fas fa-receipt"></i>
            <h3>Nenhuma conta paga ainda</h3>
            <p>As contas que você marcar como pagas aparecem aqui.</p>
          </template>
          <template v-else-if="data.bills.length">
            <i class="fas fa-check-circle"></i>
            <h3>Nada a pagar</h3>
            <p>Todas as contas cadastradas estão pagas.</p>
          </template>
          <template v-else>
            <i class="fas fa-receipt"></i>
            <h3>Nenhuma conta cadastrada</h3>
            <p>Use “Nova conta” para lançar a primeira.</p>
          </template>
        </div>
      </template>
    </div>

    <Teleport to="body">
      <div
        v-if="menuBill"
        class="row-menu-panel menu-float"
        role="menu"
        :style="{ top: menuPos.top + 'px', left: menuPos.left + 'px' }"
      >
        <button type="button" role="menuitem" @click="openDetails(menuBill); closeMenu()">
          <i class="fas fa-eye"></i> Ver detalhes
        </button>
        <button type="button" role="menuitem" @click="openEdit(menuBill); closeMenu()">
          <i class="fas fa-pen"></i> Editar
        </button>
        <button
          v-if="menuBill.status !== 'paga'"
          type="button"
          role="menuitem"
          @click="openPay(menuBill); closeMenu()"
        >
          <i class="fas fa-check-circle"></i> Marcar como paga
        </button>
        <button type="button" role="menuitem" class="is-danger" @click="deleteTarget = menuBill; closeMenu()">
          <i class="fas fa-trash"></i> Excluir
        </button>
      </div>
    </Teleport>

    <div class="modal" :class="{ 'is-open': showModal }">
      <div class="modal-content">
        <div class="modal-header">
          <h2>{{ editing ? 'Editar conta' : 'Cadastrar Nova Conta' }}</h2>
          <button type="button" class="modal-close" aria-label="Fechar" @click="showModal = false">&times;</button>
        </div>
        <form class="modal-form" @submit.prevent="submit">
          <div class="form-field">
            <label for="bill_barcode">Código de barras</label>
            <input
              id="bill_barcode"
              v-model="form.bar_code"
              type="text"
              placeholder="Número do documento"
              @input="onBarcodeInput"
            />
          </div>

          <div class="form-grid">
            <div class="form-field">
              <label for="bill_value">Valor</label>
              <input
                id="bill_value"
                :value="form.value"
                type="text"
                placeholder="R$ 0,00"
                inputmode="decimal"
                required
                @input="mask"
              />
            </div>
            <div class="form-field">
              <label for="bill_due">Vencimento</label>
              <input id="bill_due" v-model="form.due_date" type="date" required />
            </div>
          </div>

          <div class="form-field">
            <label for="bill_reference">Referente a</label>
            <input id="bill_reference" v-model="form.reference" type="text" placeholder="Ex: Energia de agosto" />
          </div>

          <div class="form-grid">
            <div class="form-field">
              <label for="bill_supplier">Fornecedor</label>
              <select id="bill_supplier" v-model="form.supplier_id">
                <option :value="null">Sem fornecedor</option>
                <option
                  v-for="sup in (data?.suppliers || []).filter(s => s.active !== false)"
                  :key="sup.id"
                  :value="sup.id"
                >{{ sup.name }}</option>
              </select>
            </div>
            <div class="form-field">
              <label for="bill_category">Categoria</label>
              <select id="bill_category" v-model="form.account_id">
                <option value="">Selecione uma categoria</option>
                <optgroup v-for="group in data?.account_groups || []" :key="group.label" :label="group.label">
                  <option v-for="account in group.accounts" :key="account.id" :value="String(account.id)">
                    {{ account.name }}
                  </option>
                </optgroup>
              </select>
            </div>
          </div>

          <div class="form-grid">
            <div class="form-field">
              <label for="bill_pix">Chave PIX (opcional)</label>
              <input id="bill_pix" v-model="form.pix_key" type="text" placeholder="CPF, CNPJ, e-mail, telefone ou aleatória" />
            </div>
            <div class="form-field">
              <label for="bill_obs">Observações</label>
              <input id="bill_obs" v-model="form.obs" type="text" placeholder="Observações opcionais" />
            </div>
          </div>

          <label class="form-check">
            <input id="bill_status" v-model="form.status" type="checkbox" />
            <span>Conta já paga</span>
          </label>

          <div class="modal-footer">
            <button type="button" class="btn btn-ghost modal-cancel" @click="showModal = false">Cancelar</button>
            <button type="submit" class="btn btn-primary" :disabled="saving">
              <i class="fas fa-check"></i> {{ saving ? 'Salvando…' : 'Salvar conta' }}
            </button>
          </div>
        </form>
      </div>
    </div>

    <div class="modal" :class="{ 'is-open': detailsModal }">
      <div class="modal-content modal-content-sm">
        <div class="modal-header">
          <h2>Detalhes da conta</h2>
          <button type="button" class="modal-close" aria-label="Fechar" @click="detailsModal = false">&times;</button>
        </div>
        <div class="modal-details">
          <div class="modal-details-item">
            <span class="label">Status:</span>
            <span>{{ detailsBill ? STATUS_LABELS[detailsBill.status] || 'Pendente' : '—' }}</span>
          </div>
          <div class="modal-details-item">
            <span class="label">Referente a:</span>
            <span>{{ detailsBill?.reference || '—' }}</span>
          </div>
          <div class="modal-details-item">
            <span class="label">Fornecedor:</span>
            <span>{{ detailsBill?.supplier_name || '—' }}</span>
          </div>
          <div class="modal-details-item">
            <span class="label">Categoria:</span>
            <span>{{ detailsBill?.category || '—' }}</span>
          </div>
          <div class="modal-details-item">
            <span class="label">Vencimento:</span>
            <span>{{ detailsBill?.due_date ? brdate(detailsBill.due_date) : '—' }}</span>
          </div>
          <div class="modal-details-item">
            <span class="label">Valor:</span>
            <span>{{ brl(detailsBill?.value) }}</span>
          </div>
          <div class="modal-details-item">
            <span class="label">Nº documento:</span>
            <span>{{ detailsBill?.bar_code || '—' }}</span>
          </div>
          <div class="modal-details-item">
            <span class="label">Lançado em:</span>
            <span>{{ detailsBill?.date_from_add ? brdate(detailsBill.date_from_add) : '—' }}</span>
          </div>
          <div class="modal-details-item">
            <span class="label">Observações:</span>
            <span>{{ detailsBill?.obs || '—' }}</span>
          </div>
        </div>
      </div>
    </div>

    <div class="modal" id="pay-modal" :class="{ 'is-open': payModal }">
      <div class="modal-content pay-modal-content">
        <div class="modal-header">
          <h2>Pagar conta</h2>
          <button type="button" class="modal-close" aria-label="Fechar" @click="payModal = false">&times;</button>
        </div>
        <div v-if="hasBarcode && hasPix" class="pay-tabs">
          <button
            type="button"
            class="pay-tab"
            :class="{ 'is-active': activePayTab === 'barcode' }"
            @click="switchPayTab('barcode')"
          >
            Código de barras
          </button>
          <button
            type="button"
            class="pay-tab"
            :class="{ 'is-active': activePayTab === 'pix' }"
            @click="switchPayTab('pix')"
          >
            PIX
          </button>
        </div>

        <div class="pay-hero">
          <span class="pay-hero-label">Valor</span>
          <span class="pay-hero-value">{{ brl(payingBill?.value) }}</span>
        </div>

        <div class="pay-pane" v-show="activePayTab === 'barcode' && hasBarcode">
          <div class="pay-barcode">
            <svg ref="barcodeSvg" id="pay-codigo-barras"></svg>
            <p v-if="!hasBarcode || barcodeEmpty" class="pay-barcode-empty">
              Este registro não possui um código de barras válido para escaneamento.
            </p>
          </div>
          <div class="pay-linedigitavel">
            <span class="label">Linha digitável:</span>
            <p id="pay-modal-barcode">{{ linhaDigitavel }}</p>
            <div class="pay-actions" v-if="linhaDigitavel !== '—'">
              <button type="button" class="btn btn-ghost btn-sm" @click="copyText(linhaDigitavel, 'barcode')">
                {{ copyFeedback === 'barcode' ? 'Copiado!' : 'Copiar código' }}
              </button>
            </div>
          </div>
        </div>

        <div class="pay-pane" v-show="activePayTab === 'pix' && hasPix">
          <div class="pix-box">
            <p class="pix-hint" v-if="!payPixPayload && !payPixImage">
              QR Code PIX gerado a partir da chave salva nesta conta.
            </p>
            <div class="pix-qr">
              <svg ref="pixQrSvg" id="pix-qr-svg"></svg>
              <img v-if="payPixImage" id="pix-img" class="pix-qr-img" :src="payPixImage" alt="QR Code PIX" />
            </div>
            <p class="pix-copiacola-label" v-if="pixCopyCola">Pix Copia e Cola:</p>
            <p id="pix-copiacola" class="pix-copiacola">{{ pixCopyCola }}</p>
            <div class="pay-actions" v-if="pixCopyCola">
              <button type="button" class="btn btn-ghost btn-sm" @click="copyText(pixCopyCola, 'pix')">
                {{ copyFeedback === 'pix' ? 'Copiado!' : 'Copiar código PIX' }}
              </button>
            </div>
          </div>
        </div>

        <p class="pay-note">
          Pague pelo seu banco e depois marque aqui. O sistema só registra o pagamento.
        </p>

        <div class="pay-info">
          <div class="pay-info-item">
            <span class="label">Vencimento:</span>
            <span>{{ brdateShort(payingBill?.due_date) }}</span>
          </div>
          <div class="pay-info-item">
            <span class="label">Referente a:</span>
            <span>{{ payingBill?.reference || '—' }}</span>
          </div>
          <div class="pay-info-item">
            <span class="label">Fornecedor:</span>
            <span>{{ payingBill?.supplier_name || '—' }}</span>
          </div>
          <div class="pay-info-item">
            <span class="label">Categoria:</span>
            <span>{{ payingBill?.category || payingBill?.bill_type || '—' }}</span>
          </div>
          <div class="pay-info-item">
            <span class="label">Observações:</span>
            <span>{{ payingBill?.obs || '—' }}</span>
          </div>
        </div>
        <div class="modal-footer">
          <button type="button" class="btn btn-ghost modal-cancel" @click="payModal = false">Cancelar</button>
          <button
            id="pay-save-button"
            type="button"
            class="btn btn-primary"
            :disabled="saving"
            @click="confirmPay"
          >
            <i class="fas fa-check"></i> Marcar como paga
          </button>
        </div>
      </div>
    </div>

    <ConfirmDialog
      v-if="deleteTarget"
      title="Excluir conta"
      :message="`Excluir a conta \u201C${deleteTarget.reference || deleteTarget.supplier_name || 'Sem descrição'}\u201D?`"
      confirm-label="Excluir"
      danger
      @confirm="confirmDelete"
      @cancel="deleteTarget = null"
    />
  </AppShell>
</template>

<style scoped>
.muted {
  color: var(--text-muted);
  padding: 24px 4px;
}
.products-toolbar .toolbar-select-sort {
  width: 220px;
}

/* Abas A pagar / Pagas */
.bills-tabs {
  display: inline-flex;
  flex: none;
  gap: 4px;
  padding: 4px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--surface);
}
.bills-tabs button {
  min-height: 34px;
  padding: 0 14px;
  border: none;
  border-radius: 7px;
  background: transparent;
  color: var(--text-secondary);
  font: inherit;
  font-size: 14px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
}
.bills-tabs button:hover {
  background: var(--surface-hover);
}
.bills-tabs button.is-active {
  background: var(--primary-hover);
  color: #fff;
}
.bills-tab-count {
  margin-left: 4px;
  font-variant-numeric: tabular-nums;
}

/* Grupos por vencimento */
.bill-group {
  margin-bottom: 20px;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--surface);
  overflow: hidden;
}
.bill-group-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  padding: 12px 20px;
  border-bottom: 1px solid var(--border);
  background: var(--surface-hover);
}
.bill-group-head h2 {
  font-size: 15px;
  font-weight: 700;
}
.bill-group-count {
  font-size: 13px;
  color: var(--text-secondary);
}
.bill-group-head strong {
  margin-left: auto;
  font-size: 15px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.is-overdue .bill-group-head {
  background: var(--danger-soft);
  color: #991b1b;
}
.is-today .bill-group-head {
  background: var(--warning-soft);
  color: #92400e;
}
.is-overdue .bill-group-count,
.is-today .bill-group-count {
  color: inherit;
}
.is-overdue .bill-due {
  color: #b91c1c;
}
.is-today .bill-due {
  color: #92400e;
}

.bill-list {
  margin: 0;
  padding: 0;
  list-style: none;
}
.bill-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 170px 130px auto 36px;
  grid-template-areas: 'main when value pay menu';
  align-items: center;
  gap: 16px;
  padding: 12px 12px 12px 20px;
}
.bill-row + .bill-row {
  border-top: 1px solid var(--border);
}
.bill-row:hover {
  background: var(--surface-hover);
}
.bill-main {
  grid-area: main;
  min-width: 0;
}
.bill-title {
  display: block;
  font-weight: 600;
  overflow-wrap: anywhere;
}
.bill-sub {
  display: block;
  margin-top: 2px;
  font-size: 13px;
  font-weight: 400;
  color: var(--text-secondary);
}
.bill-when {
  grid-area: when;
  font-size: 14px;
  font-weight: 600;
}
.bill-value {
  grid-area: value;
  font-size: 16px;
  font-weight: 700;
  text-align: right;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.bill-pay {
  grid-area: pay;
  min-height: 36px;
}
.bill-row .row-menu {
  grid-area: menu;
}
.pay-note {
  margin: 16px 28px 0;
  text-align: center;
  font-size: 13px;
  color: var(--text-secondary);
}

/* Menu flutuante via Teleport: fixo na viewport, acima de tudo */
.menu-float {
  position: fixed;
  top: auto;
  right: auto;
  bottom: auto;
  z-index: 1200;
}

@media (max-width: 720px) {
  .stats-row {
    grid-template-columns: 1fr 1fr;
    gap: 10px;
  }
  .bills-tabs {
    flex: 1 0 100%;
  }
  .bills-tabs button {
    flex: 1;
  }
  .products-toolbar .toolbar-select-sort {
    flex: 1 1 100%;
    width: auto;
  }
  .bill-group-head {
    padding: 12px 16px;
  }
  .bill-row {
    grid-template-columns: minmax(0, 1fr) auto 36px;
    grid-template-areas:
      'main value menu'
      'when pay pay';
    gap: 10px 12px;
    padding: 14px 8px 14px 16px;
  }
  .bill-pay {
    margin-right: 8px;
    min-width: 96px;
    justify-content: center;
  }
}
/* O products.css redefine .modal-content (520px) após o bills.css; força a
   largura original do modal de pagamento (880px) com especificidade maior. */
.modal-content.pay-modal-content {
  max-width: min(880px, 94vw);
}
#pay-modal .pay-pane {
  padding: 4px 28px;
}
#pay-modal .modal-footer {
  padding-bottom: 20px;
}
#pay-modal .pay-info {
  margin-top: 16px;
  padding: 0 28px;
}
#pay-modal .pay-linedigitavel,
#pay-modal .pix-box {
  margin-top: 16px;
}
</style>
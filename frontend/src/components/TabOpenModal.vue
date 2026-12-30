<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { brl } from '@/utils/format'

const props = defineProps({
  /** Subtotal atual do carrinho (virará o total da comanda). */
  total: { type: Number, required: true },
  /** Itens no carrinho do balcão que podem ir para a comanda. */
  itemCount: { type: Number, default: 0 },
  /** True enquanto a requisição de abertura está em andamento. */
  loading: { type: Boolean, default: false },
})
const emit = defineEmits(['confirm', 'cancel'])

const identification = ref('')
const identificationInput = ref(null)
const print = ref(props.itemCount > 0)
/** Leva os itens do balcão para a comanda (senão ela abre vazia). */
const moveItems = ref(props.itemCount > 0)

const canConfirm = computed(
  () => identification.value.trim().length > 0 && !props.loading
)

function submit() {
  if (!canConfirm.value) return
  emit('confirm', {
    identification: identification.value.trim(),
    print: moveItems.value && print.value,
    moveItems: moveItems.value,
  })
}

function onKeydown(event) {
  if (event.key === 'Escape') {
    event.preventDefault()
    emit('cancel')
  }
}

onMounted(() => {
  document.addEventListener('keydown', onKeydown)
  // `autofocus` não tira o foco da busca do PDV
  identificationInput.value?.focus()
})
onBeforeUnmount(() => document.removeEventListener('keydown', onKeydown))
</script>

<template>
  <div class="modal is-open">
    <div class="modal-content modal-content-sm">
      <div class="modal-header">
        <h2>Nova comanda</h2>
        <button type="button" class="modal-close" aria-label="Fechar" @click="emit('cancel')">
          &times;
        </button>
      </div>

      <div class="pdv-modal-body">
        <div class="form-field">
          <label for="tab_identification">Identificação da comanda</label>
          <input
            id="tab_identification"
            ref="identificationInput"
            v-model="identification"
            type="text"
            maxlength="80"
            placeholder="Ex: Mesa 2, João, Rapaz da Saveiro…"
            autocomplete="off"
            autofocus
            @keydown.enter.prevent="submit"
          />
          <small class="tab-field-hint">É o nome que aparece na aba do PDV.</small>
        </div>

        <template v-if="itemCount > 0">
          <label class="tab-open-print tab-open-move">
            <input v-model="moveItems" type="checkbox" />
            <i class="fas fa-shopping-cart"></i>
            {{ itemCount === 1 ? 'Levar o item do balcão' : `Levar os ${itemCount} itens do balcão` }}
          </label>
          <div v-if="moveItems" class="tab-open-total">
            <span>Total da comanda</span>
            <strong>{{ brl(total) }}</strong>
          </div>
        </template>
        <p v-else class="tab-field-hint">A comanda abre vazia. Lance os itens em seguida.</p>

        <label v-if="moveItems" class="tab-open-print tab-open-ticket">
          <input v-model="print" type="checkbox" />
          <i class="fas fa-print"></i>
          Imprimir comanda
        </label>
      </div>

      <div class="modal-footer">
        <button type="button" class="btn btn-ghost modal-cancel" @click="emit('cancel')">
          Cancelar
        </button>
        <button type="button" class="btn btn-primary" :disabled="!canConfirm" @click="submit">
          <i class="fas fa-clipboard-list"></i>
          {{ loading ? 'Abrindo…' : 'Abrir comanda' }}
          <kbd>Enter</kbd>
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.modal-footer {
  margin-top: 0;
  padding: 16px 24px 20px;
}
@media (max-width: 720px) {
  .modal-footer kbd {
    display: none;
  }
}

.tab-field-hint {
  display: block;
  margin-top: 4px;
  font-size: 12px;
  color: var(--text-muted, #9ca3af);
}

.tab-open-total {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  padding: 12px 14px;
  border: 1px solid var(--border, #e5e7eb);
  border-radius: var(--brand-radius-sm, 8px);
  background: var(--surface-hover, #f9fafb);
}

.tab-open-total span {
  font-size: 12px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--text-muted, #9ca3af);
}

.tab-open-total strong {
  font-size: 22px;
  font-weight: 800;
  font-variant-numeric: tabular-nums;
}

.tab-open-print {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
  user-select: none;
}

.tab-open-print input {
  width: 16px;
  height: 16px;
  accent-color: var(--primary, #4f46e5);
  cursor: pointer;
}

.tab-open-print i {
  color: var(--text-muted, #9ca3af);
}
</style>

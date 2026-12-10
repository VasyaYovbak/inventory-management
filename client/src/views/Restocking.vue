<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div v-if="loading" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="error" class="error">{{ error }}</div>
    <div v-else>
      <div class="card budget-card">
        <div class="budget-header">
          <label for="budget-slider" class="budget-label">{{ t('restocking.budgetLabel') }}</label>
          <span class="budget-value">{{ money(budget) }}</span>
        </div>
        <input
          id="budget-slider"
          v-model.number="budget"
          type="range"
          class="budget-slider"
          min="0"
          :max="maxBudget"
          step="1"
          :disabled="maxBudget === 0"
        />
        <div class="budget-range">
          <span>{{ money(0) }}</span>
          <span>{{ money(maxBudget) }}</span>
        </div>
        <p class="budget-hint">{{ t('restocking.budgetHint') }}</p>
      </div>

      <div class="summary-grid">
        <div class="summary-card">
          <div class="summary-label">{{ t('restocking.summaryBudget') }}</div>
          <div class="summary-value">{{ money(budget) }}</div>
        </div>
        <div class="summary-card">
          <div class="summary-label">{{ t('restocking.summarySpent') }}</div>
          <div class="summary-value">{{ money(spent) }}</div>
        </div>
        <div class="summary-card">
          <div class="summary-label">{{ t('restocking.summaryRemaining') }}</div>
          <div class="summary-value">{{ money(remaining) }}</div>
        </div>
        <div class="summary-card">
          <div class="summary-label">{{ t('restocking.summaryLeadTime') }}</div>
          <div class="summary-value">{{ t('restocking.leadTimeDays', { days: orderLeadTime }) }}</div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.recommendedTitle') }} ({{ selected.length }})</h3>
          <button
            type="button"
            class="place-order-btn"
            :disabled="selected.length === 0 || submitting"
            @click="placeOrder"
          >
            {{ submitting ? t('restocking.submitting') : t('restocking.placeOrder') }}
          </button>
        </div>

        <div v-if="submitError" class="error submit-error">{{ submitError }}</div>

        <div v-if="candidates.length === 0" class="empty-state">{{ t('restocking.noRecommendations') }}</div>
        <div v-else-if="selected.length === 0" class="empty-state">{{ t('restocking.nothingToOrder') }}</div>
        <div v-else class="table-container">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.table.sku') }}</th>
                <th>{{ t('restocking.table.name') }}</th>
                <th>{{ t('restocking.table.trend') }}</th>
                <th>{{ t('restocking.table.quantity') }}</th>
                <th>{{ t('restocking.table.unitCost') }}</th>
                <th>{{ t('restocking.table.lineCost') }}</th>
                <th>{{ t('restocking.table.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in selected" :key="item.sku">
                <td><strong>{{ item.sku }}</strong></td>
                <td>{{ item.name }}</td>
                <td>
                  <span :class="['badge', item.trend]">{{ t(`trends.${item.trend}`) }}</span>
                </td>
                <td>{{ item.quantity.toLocaleString() }}</td>
                <td>{{ money(item.unitCost) }}</td>
                <td><strong>{{ money(item.lineCost) }}</strong></td>
                <td>{{ t('restocking.leadTimeDays', { days: item.leadTime }) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrency } from '../utils/currency'

// Lower rank = ordered first. Unknown trends sort last.
const TREND_RANK = { increasing: 0, stable: 1, decreasing: 2 }

export default {
  name: 'Restocking',
  setup() {
    // NOTE: the global FilterBar (period/warehouse/category/status) does not apply to this
    // page. Restocking is planned across all forecasted SKUs, so no useFilters() here.
    const { t, currentCurrency } = useI18n()
    const router = useRouter()

    const loading = ref(true)
    const error = ref(null)
    const submitting = ref(false)
    const submitError = ref(null)

    const forecasts = ref([])
    const inventoryItems = ref([])
    // Budget is kept in USD internally (the backend validates in USD); it is only converted
    // for display by formatCurrency, so the value sent to the API never depends on locale.
    const budget = ref(0)

    const money = (amount) => formatCurrency(amount, currentCurrency.value)

    // On-hand stock per SKU, summed across warehouses. SKUs without a record count as 0.
    const onHandBySku = computed(() => {
      const map = new Map()
      for (const item of inventoryItems.value) {
        map.set(item.sku, (map.get(item.sku) || 0) + item.quantity_on_hand)
      }
      return map
    })

    // Items that need restocking, ranked by priority.
    // Ranking: increasing-demand items first because they are the most likely to stock out,
    // then by absolute growth (forecast - current) so the biggest demand jumps get the
    // budget before smaller ones. Combined with the greedy fill below, this spends a
    // limited budget on the items where being short hurts most.
    const candidates = computed(() => {
      const seen = new Set()
      const list = []
      for (const f of forecasts.value) {
        if (seen.has(f.item_sku)) continue // backend rejects duplicate SKUs
        seen.add(f.item_sku)
        const onHand = onHandBySku.value.get(f.item_sku) || 0
        const quantity = Math.max(0, f.forecasted_demand - onHand)
        if (quantity <= 0) continue
        // Work in integer cents so sums never drift from float error and we cannot
        // overspend the budget by a fraction of a cent when the server re-checks it.
        const unitCents = Math.round(f.unit_cost * 100)
        list.push({
          sku: f.item_sku,
          name: f.item_name,
          trend: f.trend,
          growth: f.forecasted_demand - f.current_demand,
          quantity,
          unitCost: unitCents / 100,
          lineCents: unitCents * quantity,
          leadTime: f.lead_time_days
        })
      }
      return list.sort((a, b) => {
        const rankDiff = (TREND_RANK[a.trend] ?? 3) - (TREND_RANK[b.trend] ?? 3)
        if (rankDiff !== 0) return rankDiff
        return b.growth - a.growth
      })
    })

    // Slider max: the cost of restocking every candidate, so the top of the slider orders everything.
    const maxBudget = computed(() => {
      const cents = candidates.value.reduce((sum, c) => sum + c.lineCents, 0)
      return Math.ceil(cents / 100)
    })

    // Greedy fill: take each whole item if it fits in what is left, otherwise skip it and
    // keep going so cheaper lower-ranked items can still use the leftover budget.
    // Whole items only: partial quantities would under-cover forecasted demand.
    const selected = computed(() => {
      let remainingCents = Math.round(budget.value * 100)
      const picked = []
      for (const c of candidates.value) {
        if (c.lineCents <= remainingCents) {
          remainingCents -= c.lineCents
          picked.push({ ...c, lineCost: c.lineCents / 100 })
        }
      }
      return picked
    })

    const spent = computed(() => selected.value.reduce((sum, i) => sum + i.lineCents, 0) / 100)
    const remaining = computed(() => Math.max(0, budget.value - spent.value))
    // The order arrives when its slowest item does.
    const orderLeadTime = computed(() =>
      selected.value.reduce((max, i) => Math.max(max, i.leadTime), 0)
    )

    const loadData = async () => {
      try {
        loading.value = true
        error.value = null
        const [forecastData, inventoryData] = await Promise.all([
          api.getDemandForecasts(),
          api.getInventory()
        ])
        forecasts.value = forecastData
        inventoryItems.value = inventoryData
        // Default to about half of the full-restock cost
        budget.value = Math.round(maxBudget.value * 0.5)
      } catch (err) {
        error.value = t('restocking.loadFailed') + ': ' + err.message
        console.error('Load error:', err)
      } finally {
        loading.value = false
      }
    }

    const placeOrder = async () => {
      if (selected.value.length === 0 || submitting.value) return
      try {
        submitting.value = true
        submitError.value = null
        // Only sku and quantity are sent; the server owns prices.
        await api.createRestockingOrder({
          budget: budget.value,
          items: selected.value.map(i => ({ sku: i.sku, quantity: i.quantity }))
        })
        router.push('/orders')
      } catch (err) {
        const detail = err.response?.data?.detail
        // FastAPI 422 validation errors can return detail as an array of objects
        submitError.value = typeof detail === 'string' ? detail : t('restocking.orderFailed')
        console.error('Order error:', err)
      } finally {
        submitting.value = false
      }
    }

    onMounted(loadData)

    return {
      t,
      loading,
      error,
      submitting,
      submitError,
      budget,
      maxBudget,
      candidates,
      selected,
      spent,
      remaining,
      orderLeadTime,
      money,
      placeOrder
    }
  }
}
</script>

<style scoped>
.budget-card {
  margin-bottom: 1.5rem;
  padding: 1.5rem;
}

.budget-header {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 1rem;
}

.budget-label {
  font-size: 0.875rem;
  font-weight: 600;
  color: #64748b;
  text-transform: uppercase;
  letter-spacing: 0.05em;
}

.budget-value {
  font-size: 1.5rem;
  font-weight: 700;
  color: #0f172a;
}

.budget-slider {
  -webkit-appearance: none;
  appearance: none;
  width: 100%;
  height: 6px;
  border-radius: 3px;
  background: #e2e8f0;
  outline: none;
  cursor: pointer;
}

.budget-slider::-webkit-slider-thumb {
  -webkit-appearance: none;
  appearance: none;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: #2563eb;
  border: 2px solid white;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.3);
}

.budget-slider::-moz-range-thumb {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: #2563eb;
  border: 2px solid white;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.3);
}

.budget-slider:focus-visible::-webkit-slider-thumb {
  outline: 2px solid #93c5fd;
  outline-offset: 2px;
}

.budget-slider:focus-visible::-moz-range-thumb {
  outline: 2px solid #93c5fd;
  outline-offset: 2px;
}

.budget-slider:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.budget-range {
  display: flex;
  justify-content: space-between;
  margin-top: 0.5rem;
  font-size: 0.813rem;
  color: #64748b;
}

.budget-hint {
  margin: 0.75rem 0 0;
  font-size: 0.875rem;
  color: #64748b;
}

.summary-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 1rem;
  margin-bottom: 1.5rem;
}

.summary-card {
  background: white;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  padding: 1rem 1.25rem;
}

.summary-label {
  font-size: 0.813rem;
  font-weight: 600;
  color: #64748b;
  text-transform: uppercase;
  letter-spacing: 0.05em;
}

.summary-value {
  margin-top: 0.25rem;
  font-size: 1.5rem;
  font-weight: 700;
  color: #0f172a;
}

.place-order-btn {
  padding: 0.5rem 1.25rem;
  background: #2563eb;
  color: white;
  border: none;
  border-radius: 6px;
  font-size: 0.875rem;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.2s;
}

.place-order-btn:hover:not(:disabled) {
  background: #1d4ed8;
}

.place-order-btn:disabled {
  background: #94a3b8;
  cursor: not-allowed;
}

.submit-error {
  margin-bottom: 1rem;
}

.empty-state {
  padding: 2rem;
  text-align: center;
  color: #64748b;
}
</style>

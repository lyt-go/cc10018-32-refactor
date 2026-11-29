<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="isRedTide && reviewList.length" class="review-section" data-testid="red-tide-reviews">
      <h3>赤潮复查</h3>
      <div v-for="review in reviewList" :key="review.review_id" class="review-card" :data-testid="`review-card-${review.alert_id}`">
        <div class="review-head">
          <strong>{{ review.review_id }}</strong>
          <span>赤潮记录 #{{ review.alert_id }} · {{ review.area }}</span>
          <span class="review-status">{{ review.status }}</span>
        </div>
        <p class="review-message">{{ review.message }}</p>
        <p v-if="review.current_team" class="review-team" data-testid="review-current-team">
          当前负责班组：{{ review.current_team }}
        </p>
        <button
          v-if="review.can_resume"
          class="link"
          type="button"
          :data-testid="`resume-${review.alert_id}`"
          @click="resumeReview(review)"
        >
          续办
        </button>
      </div>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import {
  initiateRedTideReview,
  listRedTideReviews,
  resumeRedTideReview,
} from '@/api/pipeline-service'
import type { RedTideReview } from '@/data/pipeline-types'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const isRedTide = meta.key === 'red_tide_alert'
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const reviewList = ref<RedTideReview[]>([])
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === meta.statuses[meta.statuses.length - 1]).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    if (isRedTide && action === '发起复查') {
      await startReview(row)
      return
    }
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

/** 赤潮工作台：依据本轮营养盐分析证据发起复查。 */
async function startReview(row: EntryRow) {
  // 值班员提交后若断线，接班者重试要沿用同一个幂等键，避免重复受理。
  const storageKey = `red-tide-review-request:${row.id}`
  let requestKey = sessionStorage.getItem(storageKey)
  if (!requestKey) {
    requestKey = `alert-${row.id}-${Date.now()}`
    sessionStorage.setItem(storageKey, requestKey)
  }
  const response = await initiateRedTideReview(Number(row.id), {
    requestId: requestKey,
    reviewer: '赤潮值班员',
  })
  if (!response.ok) throw new Error(response.message)
  await loadReviews()
}

async function resumeReview(review: RedTideReview) {
  errorMessage.value = ''
  try {
    const response = await resumeRedTideReview(review.review_id)
    if (!response.ok) throw new Error(response.message)
    await loadReviews()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '续办失败'
  }
}

async function loadReviews() {
  if (!isRedTide) return
  await reload()
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
    if (isRedTide) {
      const all: RedTideReview[] = []
      for (const row of payload.items) {
        try {
          all.push(...(await listRedTideReviews(Number(row.id))))
        } catch {
          // 单条记录没有复查件时忽略
        }
      }
      reviewList.value = all
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>

<style scoped>
.review-section { margin-top: 1.5rem; }
.review-card {
  padding: 0.75rem; margin-top: 0.5rem; background: var(--bg-card, #fff);
  border: 1px solid var(--border, #e0e0e0); border-radius: 6px;
}
.review-head { display: flex; gap: 0.75rem; align-items: center; flex-wrap: wrap; }
.review-status { font-weight: 600; color: var(--color-warning, #e67e22); }
.review-message { margin: 0.25rem 0; color: var(--text-secondary, #666); font-size: 0.9rem; }
.review-team { margin: 0.25rem 0; color: #2e7d32; font-size: 0.9rem; }
</style>

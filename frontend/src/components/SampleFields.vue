<script setup lang="ts">
import { computed } from 'vue'
import { recordLabel } from '../reference'
import type { SampleDraft, SampleOptions } from '../samples'

const row = defineModel<SampleDraft>({ required: true })
const props = defineProps<{ options: SampleOptions; disabled?: boolean; defaults?: boolean; hideReview?: boolean }>()
const selectionWarning = computed(() => {
  const bottle = props.options.bottles.find((item) => item.id === row.value.bottle_id)
  const ids = bottle?.indicator_ids
  return Array.isArray(ids) && ids.some((id) => !props.options.indicators.find((item) => item.id === id)?.active)
})

function useBottle() {
  const bottle = props.options.bottles.find((item) => item.id === row.value.bottle_id)
  if (!selectionWarning.value && Array.isArray(bottle?.indicator_ids)) row.value.indicator_ids = [...bottle.indicator_ids]
}

function changeWater() {
  const site = props.options.sites.find((item) => item.id === row.value.site_id)
  if (site && row.value.category && site.category !== row.value.category) row.value.site_id = null
}

function chooseSite() {
  const site = props.options.sites.find((item) => item.id === row.value.site_id)
  if (site && !row.value.category) row.value.category = String(site.category)
}

function useFavorites() {
  row.value.indicator_ids = [...new Set([...row.value.indicator_ids,
    ...props.options.indicators.filter((item) => item.active && props.options.favoriteIds.includes(item.id)).map((item) => item.id)])]
}
</script>

<template>
  <fieldset class="sample-fields" :disabled="disabled">
    <label v-if="!defaults">瓶身原编号<input v-model="row.original_code" class="entry-input" maxlength="160" /></label>
    <label>采样日期<input v-model="row.sampled_on" class="entry-input" type="date" /></label>
    <label v-if="!defaults">单瓶实际接收时间<input v-model="row.received_at" class="entry-input" type="datetime-local" /></label>
    <label v-if="!defaults">水样类别<select v-model="row.category" class="entry-input" @change="changeWater">
      <option value="">采用识别建议或待核对</option>
      <option v-for="category in options.categories" :key="category">{{ category }}</option>
    </select></label>
    <label v-if="!defaults">点位<select v-model="row.site_id" class="entry-input" :disabled="row.blind" @change="chooseSite">
      <option :value="null">不手工指定</option>
      <option v-for="site in options.sites.filter(item => item.id === row.site_id || (item.active && (!row.category || row.category === item.category)))"
        :key="site.id" :value="site.id">{{ site.display_code }} · {{ recordLabel(site) }}</option>
    </select></label>
    <label>分瓶组合<select v-model="row.bottle_id" class="entry-input">
      <option :value="null">不选择组合</option>
      <option v-for="item in options.bottles.filter(item => item.active || item.id === row.bottle_id)"
        :key="item.id" :value="item.id">{{ recordLabel(item) }}</option>
    </select></label>
    <div v-if="row.bottle_id" class="reference-actions">
      <el-button :disabled="disabled || selectionWarning" text @click="useBottle">采用组合指标</el-button>
      <p v-if="selectionWarning" class="reference-error">组合含停用指标。新关联时请更换组合或清除组合后选择指标。</p>
    </div>
    <label class="reference-full-field">拟检指标
      <el-select v-model="row.indicator_ids" aria-label="拟检指标" multiple filterable :multiple-limit="200" :disabled="disabled" placeholder="可选拟检指标">
        <el-option v-for="item in options.indicators.filter(item => item.active || row.indicator_ids.includes(item.id))"
          :key="item.id" :label="recordLabel(item)" :value="item.id" />
      </el-select>
      <el-button v-if="options.favoriteIds.length" text :disabled="disabled" @click="useFavorites">加入个人常用指标</el-button>
    </label>
    <label v-if="!defaults">备注<textarea v-model="row.notes" class="entry-input" rows="2" maxlength="500" /></label>
    <div v-if="!defaults" class="sample-checks">
      <label><input v-model="row.auto_match" type="checkbox" /> 自动关联可靠点位</label>
      <label><input v-model="row.blind" type="checkbox" @change="row.blind && (row.site_id = null)" /> 盲样，不关联点位</label>
      <label v-if="!hideReview"><input v-model="row.reviewed" type="checkbox" /> 已人工核对本瓶资料</label>
    </div>
  </fieldset>
</template>

<script setup lang="ts">
defineProps<{row:any}>()
</script>

<template>
  <dl class="review-failure">
    <dt>失败阶段</dt><dd>{{row.failure_stage || '历史记录未提供'}}</dd>
    <dt>失败原因</dt><dd>{{row.error || '历史记录未提供'}}</dd>
    <dt>尝试次数</dt><dd>{{row.attempt_count ?? '历史记录未提供'}}</dd>
    <dt>当前状态</dt><dd>待重新复核</dd>
  </dl>
</template>

<style scoped>
.review-failure { display:grid; grid-template-columns:max-content 1fr; gap:.45rem 1rem }
.review-failure dt { font-weight:600 }
.review-failure dd { margin:0; white-space:pre-wrap; overflow-wrap:anywhere }
</style>

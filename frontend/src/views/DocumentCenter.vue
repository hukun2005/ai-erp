<script setup>
import { ref } from 'vue'
import TemplatePanel from './document-center/TemplatePanel.vue'
import RecognitionPanel from './document-center/RecognitionPanel.vue'
import GenerationPanel from './document-center/GenerationPanel.vue'
import PrintPanel from './document-center/PrintPanel.vue'

const tab = ref('templates')
</script>

<template>
  <div class="page document-center">
    <div class="page-header">
      <div>
        <h2 class="page-title">智能单据中心</h2>
        <p class="page-desc">上传一次企业单据格式，后续按真实业务数据自动选择模板、填充、预览与打印。</p>
      </div>
      <div class="header-tags">
        <el-tag type="success" effect="plain">模板长期复用</el-tag>
        <el-tag type="info" effect="plain">真实业务数据</el-tag>
        <el-tag type="warning" effect="plain">识别结果需人工确认</el-tag>
      </div>
    </div>

    <el-tabs v-model="tab" class="dc-tabs">
      <el-tab-pane label="模板管理" name="templates">
        <TemplatePanel />
      </el-tab-pane>
      <el-tab-pane label="单据生成" name="generation" lazy>
        <GenerationPanel />
      </el-tab-pane>
      <el-tab-pane label="图片及文件识别" name="recognition" lazy>
        <RecognitionPanel />
      </el-tab-pane>
      <el-tab-pane label="打印中心" name="print" lazy>
        <PrintPanel />
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<style scoped>
.document-center {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.page-desc {
  margin: 6px 0 0;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.header-tags {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.dc-tabs {
  background: var(--el-bg-color);
  border-radius: 12px;
  padding: 4px 18px 18px;
  border: 1px solid var(--el-border-color-lighter);
}
</style>

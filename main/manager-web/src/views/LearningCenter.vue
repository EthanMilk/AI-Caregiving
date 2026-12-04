<template>
  <div v-if="$route.query.section === 'books'" class="learning-shelf-page">
    <HeaderBar />
    <MallBookshelf />
  </div>
  <LearningManagement v-else />
</template>
<script>
import HeaderBar from '@/components/HeaderBar.vue'
import LearningManagement from './LearningManagement.vue'

export default {
  components: {
    HeaderBar, LearningManagement,
    MallBookshelf: () => import(/* webpackChunkName: "learning-bookshelf" */ '@/components/mall/MallBookshelf.vue')
  }
}
</script>

<template>
  <div class="mall-page">
    <HeaderBar />
    <MallStorefront />
  </div>
</template>
<script>
import HeaderBar from '@/components/HeaderBar.vue';
import MallStorefront from '@/components/mall/MallStorefront.vue';

export default {
  name: 'PointsMall',
  components: { HeaderBar, MallStorefront }
};
</script>
<style>
.mall-nav-link {
  text-decoration: none;
  color: inherit;
}
.mall-page {
  min-height: 100vh;
  background: #fbf7f1;
}
</style>

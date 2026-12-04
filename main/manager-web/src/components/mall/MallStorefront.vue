<template>
  <main ref="storefront" aria-label="积分商城"></main>
</template>

<script>
import { getServiceUrl } from '@/apis/api';
import { mallShelfLocation } from '@/utils/mallShelfRoute.mjs';
import { mountMall } from '../../../../manager-api/src/main/resources/static/mall-ui/app.js';
import '../../../../manager-api/src/main/resources/static/mall-ui/mall.css';

export default {
  name: 'MallStorefront',
  mounted() {
    this.mall = mountMall(this.$refs.storefront, {
      base: getServiceUrl(),
      initialHome: token => window.takeKnowledgeMallHome && window.takeKnowledgeMallHome(token),
      token: () => {
        const value = localStorage.getItem('token');
        return value ? JSON.parse(value).token : '';
      },
      initial: this.$route.query,
      childId: () => this.$route.query.childId,
      route: (view, id) => this.$router.push({
        path: '/mall',
        query: { ...this.shelfContext(), ...(view === 'home' ? {} : { view }), ...(id ? { id } : {}) }
      }).catch(() => {}),
      shelf: () => this.$router.push(mallShelfLocation(this.shelfContext())),
      login: () => this.$router.replace({ name: 'login' })
    });
  },
  methods: {
    shelfContext() {
      const { familyId, childId, ageStage, agentId } = this.$route.query
      return { familyId, childId, ageStage, agentId }
    }
  },
  watch: {
    '$route.query'(query) {
      if (!['shelf', 'reader'].includes(query.view)) this.mall.open(query);
    }
  },
  beforeDestroy() {
    this.mall.destroy();
  }
};
</script>

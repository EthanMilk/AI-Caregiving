<template>
  <section class="family-points">
    <div class="points-heading">
      <h3>家长成长积分</h3>
      <router-link :to="{ path: '/mall', query: { view: 'wallet' } }">积分明细 ›</router-link>
    </div>
    <p v-if="overview">可用 {{ Number(overview.available).toLocaleString('zh-CN') }} 积分</p>
    <p v-else role="status">{{ message }}</p>
    <ul v-if="recent.length">
      <li v-for="entry in recent" :key="entry.id">
        <span>{{ entry.note }}</span
        ><strong>{{ entry.delta > 0 ? '+' : '' }}{{ entry.delta }}</strong>
      </li>
    </ul>
  </section>
</template>
<script>
import RequestService from '@/apis/httpRequest'
import { getServiceUrl } from '@/apis/api'
export default {
  name: 'FamilyMallPoints',
  data: () => ({ overview: null, recent: [], message: '正在读取账户积分…' }),
  mounted() {
    const failed = () => {
      this.message = '暂时无法读取积分，请稍后查看明细。'
    }
    RequestService.sendRequest()
      .url(getServiceUrl() + '/mall/wallet')
      .method('GET')
      .success((res) => {
        if (res.data?.code !== 0) return failed()
        const { overview, ledger } = res.data.data
        this.overview = overview
        this.recent = ledger.slice(0, 3)
      })
      .fail(failed)
      .networkFail(failed)
      .send()
  }
}
</script>
<style scoped>
.family-points {
  background: #fff9eb;
  border: 1px solid #eee1be;
  border-radius: 14px;
  padding: 16px 20px;
  margin: 12px 0;
  color: #293850;
}
.points-heading,
.family-points li {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
}
.points-heading h3,
.family-points p {
  margin: 0;
}
.points-heading a {
  color: #194b91;
}
.family-points p {
  margin-top: 6px;
}
.family-points ul {
  list-style: none;
  padding: 0;
  margin: 9px 0 0;
}
.family-points li {
  font-size: 14px;
  padding: 3px 0;
}
</style>

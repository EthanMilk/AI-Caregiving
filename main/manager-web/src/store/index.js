import { goToPage } from "@/utils";
import Vue from 'vue';
import Vuex from 'vuex';
import Api from '../apis/api';
import Constant from '../utils/constant';
import { contextStorageKey, mergeContext, normalizeContext } from '@/utils/associationContext.mjs';

Vue.use(Vuex)

export default new Vuex.Store({
  state: {
    token: '',
    userInfo: {}, // 添加用户信息存储
    deviceContext: null,
    pubConfig: { // 添加公共配置存储
      version: '',
      beianIcpNum: 'null',
      beianGaNum: 'null',
      allowUserRegister: false,
      sm2PublicKey: ''
    }
  },
  getters: {
    getToken(state) {
      if (!state.token) {
        state.token = localStorage.getItem('token')
      }
      return state.token
    },
    getUserInfo(state) {
      return state.userInfo
    },
    getPubConfig(state) {
      return state.pubConfig
    }
  },
  mutations: {
    setToken(state, token) {
      state.token = token
      localStorage.setItem('token', token)
    },
    setUserInfo(state, userInfo) {
      const previousKey = contextStorageKey(state.userInfo);
      const nextKey = contextStorageKey(userInfo);
      if (previousKey !== nextKey) {
        try { state.deviceContext = nextKey ? normalizeContext(JSON.parse(localStorage.getItem(nextKey) || '{}')) : null; }
        catch (_) { state.deviceContext = null; }
      }
      state.userInfo = userInfo
      localStorage.setItem('userInfo', JSON.stringify(userInfo))
    },
    setPubConfig(state, config) {
      state.pubConfig = config
      localStorage.setItem('pubConfig', JSON.stringify(config))
    },
    clearAuth(state) {
      const key = contextStorageKey(state.userInfo);
      if (key) localStorage.removeItem(key);
      state.deviceContext = null;
      state.token = ''
      state.userInfo = {}
      localStorage.removeItem('token')
      localStorage.removeItem('userInfo')
    },
    setDeviceContext(state, selection) {
      const key = contextStorageKey(state.userInfo);
      if (!key) return;
      state.deviceContext = mergeContext(state.deviceContext || {}, selection);
      try { localStorage.setItem(key, JSON.stringify(state.deviceContext)); } catch (_) { /* Selection remains available in this session. */ }
    }
  },
  actions: {
    // 添加 logout action
    logout({ commit }) {
      return new Promise((resolve) => {
        commit('clearAuth')
        goToPage(Constant.PAGE.LOGIN, true);
      })
    },
    // 添加获取公共配置的 action
    fetchPubConfig({ commit }) {
      return new Promise((resolve) => {
        Api.user.getPubConfig(({ data }) => {
          if (data.code === 0) {
            commit('setPubConfig', data.data);
          }
          resolve();
        });
      });
    }
  },
  modules: {
  }
})

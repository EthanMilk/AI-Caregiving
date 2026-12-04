<script>
import { Drawer } from 'element-ui';

// Element UI 2 gives every drawer the same title ID, including hidden drawers.
export default {
  name: 'AccessibleDrawer',
  extends: Drawer,
  mounted() { this.labelDialog(); },
  updated() { this.labelDialog(); },
  methods: {
    labelDialog() {
      const dialog = this.$refs.drawer;
      if (!dialog) return;
      const header = dialog.querySelector('.el-drawer__header');
      if (!header) { dialog.removeAttribute('aria-labelledby'); return; }
      header.id = `drawer-header-${this._uid}`;
      const title = header.querySelector('[role="heading"]') || header;
      title.id = `drawer-title-${this._uid}`;
      dialog.setAttribute('aria-labelledby', title.id);
    }
  }
};
</script>

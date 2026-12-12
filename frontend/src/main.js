import { createApp } from 'vue';
import App from './App.vue';
import { installAssetRecovery } from './assetRecovery';
import './tokens.css';
import './styles.css';
import './syntaxHighlight.css';
import './workspace.css';

if (!window.__WFS_UNSUPPORTED_BROWSER__) {
  installAssetRecovery();
  createApp(App).mount('#app');
}

import '@fontsource-variable/geist';
import '@fontsource-variable/geist-mono';
import './app.css';
import './skins/studio.css';  // optional skin, active only with data-skin="studio" on <html>
import { mount } from 'svelte';
import App from './App.svelte';

mount(App, { target: document.getElementById('app') });

import '../src/story_audiobook/web/static/components/sakuga-core.js';
import { registerSakugaAction } from './src/shared/sakuga/action.jsx';
import { registerSakugaChoiceRow } from './src/shared/sakuga/choiceRow.jsx';
import { registerSakugaSelect } from './src/shared/sakuga/select.jsx';

// The landing page also opens directly from disk, outside Studio's /assets route.
window.SAKUGA_CONTROLS_CSS_URL = new URL('../language-picker.css', document.currentScript.src).href;
const fx = window.SakugaFX;
registerSakugaAction(fx);
registerSakugaChoiceRow(fx);
registerSakugaSelect(fx);

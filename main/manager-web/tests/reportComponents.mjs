import { parseComponent, compileToFunctions } from 'vue-template-compiler';
import cardSource from '../src/components/MonitorReportCard.vue?raw';
import blockSource from '../src/components/MonitorReportBlock.vue?raw';
import { buildReportDocument, paginateReportDocument, estimateReportBlock } from '../src/utils/reportDocument.mjs';
import { buildReportFocus } from '../src/utils/reportFocus.mjs';

const block = parseComponent(blockSource);
export const reportBlockForTest = { ...new Function(block.script.content.replace('export default', 'return'))(), ...compileToFunctions(block.template.content) };
const card = parseComponent(cardSource);
export const reportCardForTest = {
  ...new Function('MonitorReportBlock', 'buildReportDocument', 'paginateReportDocument', 'estimateReportBlock', 'buildReportFocus', card.script.content.replace(/^import .*;$/gm, '').replace('export default', 'return'))(reportBlockForTest, buildReportDocument, paginateReportDocument, estimateReportBlock, buildReportFocus),
  ...compileToFunctions(card.template.content)
};

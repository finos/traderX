// Cheerio and css-select still use the domhandler type guards that domutils 4 stopped re-exporting.
export * from 'domutils';
export { hasChildren, isCDATA, isComment, isDocument, isTag, isText } from 'domhandler';

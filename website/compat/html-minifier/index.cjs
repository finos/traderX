// Docusaurus loads its minifier through require(), but awaits the result.
exports.minify = async (html, options) => {
  const { minify } = await import('html-minifier');
  return minify(html, options);
};

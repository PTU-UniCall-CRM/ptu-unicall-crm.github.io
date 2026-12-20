module.exports = {
  content: {
    files: ['./index.html'],
    // the inlined build must not feed itself
    transform: { html: html => html.replace(/<style id="tw">[\s\S]*?<\/style>/, '') },
  },
  // classes assembled at run time (`bg-${c}-50` in the import summaries)
  safelist: [{ pattern: /^(bg-(emerald|blue|slate|rose|amber)-(50|100)|border-(emerald|blue|slate|rose|amber)-200|text-(emerald|blue|slate|rose|amber)-(700|800))$/ }],
  theme: { extend: {} },
  plugins: [],
};

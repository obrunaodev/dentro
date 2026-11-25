export default {
  preview: {
    host: '127.0.0.1',
    port: 18130,
    strictPort: true,
    proxy: {'/api': process.env.DENTRO_PREVIEW_API || 'http://127.0.0.1:18129'},
  },
};

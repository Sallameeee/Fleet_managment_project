/** @type {import('next').NextConfig} */
const nextConfig = {
  // a second build beside the normal one, for showing the system from one machine (qa/local_demo.bat)
  // and one that a computer with little free memory can still make
  ...(process.env.NEXT_DIST_DIR ? { distDir: process.env.NEXT_DIST_DIR, experimental: { cpus: 1, webpackMemoryOptimizations: true } } : {}),
};

export default nextConfig;

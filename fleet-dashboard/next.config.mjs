/** @type {import('next').NextConfig} */
const nextConfig = {
  // a second build beside the normal one, for showing the system from one machine (qa/local_demo.bat)
  ...(process.env.NEXT_DIST_DIR ? { distDir: process.env.NEXT_DIST_DIR } : {}),
};

export default nextConfig;

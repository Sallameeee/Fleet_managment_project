/** @type {import('next').NextConfig} */
const nextConfig = {
  output: process.env.DASHBOARD_STANDALONE === "1" ? "standalone" : undefined,
};

export default nextConfig;

import {defineConfig} from '@playwright/test';
export default defineConfig({testDir:'./tests',workers:1,use:{baseURL:'http://127.0.0.1:1421',channel:'msedge',viewport:{width:1280,height:850}},webServer:{command:'npm run preview -- --port 1421 --strictPort',url:'http://127.0.0.1:1421',reuseExistingServer:false}});

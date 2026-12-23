# Development build for Angular frontend
FROM node:24-bookworm-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202

# Install dependencies and build tools for node-gyp
RUN apt-get update && apt-get install -y \
    python3 \
    make \
    g++ \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Copy package files and install dependencies
COPY package*.json ./
# Install the locked build dependencies
RUN npm ci

# Copy all source files including angular.json
COPY . .

EXPOSE 18093
CMD ["npm", "run", "start-prod"]
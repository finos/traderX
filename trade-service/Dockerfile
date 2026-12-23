FROM eclipse-temurin:21-jre-noble@sha256:24993b031606539deb2743c4623a63285995177fcabbf8f99378a241dddab5f7
# Canonical base OS security refresh
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/app
COPY build/libs/*.jar app.jar
EXPOSE 18092
ENTRYPOINT ["java", "-jar", "/opt/app/app.jar"]

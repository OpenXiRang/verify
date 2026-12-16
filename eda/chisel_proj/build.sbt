ThisBuild / scalaVersion := "2.13.15"
ThisBuild / organization := "org.openxirang"
ThisBuild / version := "0.1.0"

lazy val root = (project in file("."))
  .settings(
    name := "xr-chisel-cnt",
    mimaPreviousArtifacts := Set.empty,
    libraryDependencies ++= Seq(
      "org.chipsalliance" %% "chisel" % "6.0.0",
      "edu.berkeley.cs" %% "chiseltest" % "6.0.0" % Test
    ),
    scalacOptions ++= Seq("-language:reflectiveCalls", "-deprecation", "-feature"),
    addCompilerPlugin("org.chipsalliance" % "chisel-plugin" % "6.0.0" cross CrossVersion.full)
  )
